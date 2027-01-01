import os
import datetime
import random
import json
import urllib.request
import functools
from urllib.parse import parse_qs, unquote, urlparse
import jwt
from dotenv import load_dotenv
from flask import Flask, request, jsonify
from flask_cors import CORS
import psycopg2
from psycopg2.extras import RealDictCursor
from werkzeug.security import generate_password_hash, check_password_hash
from email_service import send_task_applied_notification, send_task_approved_notification

try:
    from google import genai
    from google.genai import types as genai_types
    from google.genai import errors as genai_errors
except ImportError:
    genai = None
    genai_types = None
    genai_errors = None

load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))

app = Flask(__name__)

# CORS: FRONTEND_URL is a comma-separated list of allowed origins (e.g. Vercel URL).
# Production/Render requires FRONTEND_URL so the browser can call this API with credentials.
_is_production = bool(os.getenv('RENDER') or os.getenv('FLASK_ENV') == 'production')
_frontend_url = os.getenv('FRONTEND_URL', '')
allowed_origins = [origin.strip() for origin in _frontend_url.split(',') if origin.strip()]
if not _is_production:
    for _local_origin in ('http://localhost:3000', 'http://127.0.0.1:3000'):
        if _local_origin not in allowed_origins:
            allowed_origins.append(_local_origin)

_cors_kwargs = {
    'supports_credentials': True,
    'allow_headers': ['Content-Type', 'Authorization'],
    'methods': ['GET', 'POST', 'PUT', 'DELETE', 'OPTIONS', 'PATCH'],
}
if allowed_origins:
    CORS(app, origins=allowed_origins, **_cors_kwargs)
elif _is_production:
    print('WARNING: FRONTEND_URL is not set. Set it to your Vercel origin so the browser can call this API.')
    CORS(app, origins=[], **_cors_kwargs)
else:
    CORS(app)

JWT_SECRET = os.getenv('JWT_SECRET')
if not JWT_SECRET:
    if os.getenv('RENDER') or os.getenv('FLASK_ENV') == 'production':
        raise RuntimeError("FATAL: JWT_SECRET environment variable is missing in production environment!")
    JWT_SECRET = 'dev_only_fallback_jwt_secret_key_change_in_production'

TWOFACTOR_API_KEY = os.getenv('TWOFACTOR_API_KEY', '')


def _clean_env(key, default=''):
    val = os.getenv(key, default)
    if val is None:
        return default
    return str(val).strip().strip('"').strip("'")


def _resolve_sslmode(host, url_ssl=None, env_ssl=None):
    """
    Neon and Render external hosts need TLS.
    Internal Render hosts (e.g. dpg-xxxxx-a) fail if sslmode=require is forced.
    """
    host = (host or '').lower()
    if url_ssl:
        return url_ssl
    if env_ssl:
        return env_ssl
    if 'neon.tech' in host or 'render.com' in host:
        return 'require'
    return None


def _should_retry_without_ssl(host):
    """Do not drop TLS for Neon or other public cloud hosts that require it."""
    host = (host or '').lower()
    if 'neon.tech' in host or 'render.com' in host:
        return False
    return True


def get_db_connection():
    """Connect to PostgreSQL using Render DATABASE_URL or discrete DB_* vars."""
    database_url = _clean_env('DATABASE_URL') or _clean_env('POSTGRES_URL')
    env_ssl = _clean_env('DB_SSLMODE') or None

    if database_url:
        if database_url.startswith('postgres://'):
            database_url = 'postgresql://' + database_url[len('postgres://'):]
        parsed = urlparse(database_url)
        query = parse_qs(parsed.query)
        url_ssl = (query.get('sslmode') or [None])[0]
        dbname = unquote((parsed.path or '/').lstrip('/'))
        if not parsed.hostname or not dbname:
            raise RuntimeError('DATABASE_URL is missing host or database name')

        connect_kwargs = {
            'host': parsed.hostname,
            'dbname': dbname,
            'user': unquote(parsed.username) if parsed.username else None,
            'password': unquote(parsed.password) if parsed.password else '',
            'port': parsed.port or 5432,
            'connect_timeout': 15,
        }
        sslmode = _resolve_sslmode(parsed.hostname, url_ssl, env_ssl)
        if sslmode:
            connect_kwargs['sslmode'] = sslmode
        print(f"DB connect host={parsed.hostname} db={dbname} sslmode={sslmode or 'default'}")
        try:
            return psycopg2.connect(**connect_kwargs)
        except psycopg2.OperationalError as err:
            if 'sslmode' in connect_kwargs and _should_retry_without_ssl(parsed.hostname):
                print(f"DB connect with sslmode={sslmode} failed, retrying without sslmode: {err}")
                connect_kwargs.pop('sslmode', None)
                return psycopg2.connect(**connect_kwargs)
            raise

    host = _clean_env('DB_HOST', 'localhost')
    dbname = _clean_env('DB_NAME')
    user = _clean_env('DB_USER')
    password = _clean_env('DB_PASSWORD')
    port = _clean_env('DB_PORT', '5432') or '5432'

    if not dbname or not user:
        raise RuntimeError(
            'Database configuration is missing. Set DATABASE_URL (Render) or DB_NAME and DB_USER.'
        )

    connect_kwargs = {
        'host': host,
        'dbname': dbname,
        'user': user,
        'password': password,
        'port': port,
        'connect_timeout': 15,
    }
    sslmode = _resolve_sslmode(host, None, env_ssl)
    if sslmode:
        connect_kwargs['sslmode'] = sslmode
    print(f"DB connect host={host} db={dbname} sslmode={sslmode or 'default'}")
    try:
        return psycopg2.connect(**connect_kwargs)
    except psycopg2.OperationalError as err:
        if 'sslmode' in connect_kwargs and _should_retry_without_ssl(host):
            connect_kwargs.pop('sslmode', None)
            return psycopg2.connect(**connect_kwargs)
        raise



def normalize_code(value):
    if value is None:
        return ''
    return str(value).strip()


def password_matches(stored, provided):
    if not stored or not provided:
        return False
    stored = str(stored)
    if stored.startswith(('pbkdf2:', 'scrypt:', 'argon2:')):
        try:
            return check_password_hash(stored, provided)
        except Exception:
            return False
    return stored == provided

def format_date(val):
    if isinstance(val, (datetime.date, datetime.datetime)):
        return val.isoformat()
    return str(val) if val is not None else None

def generate_token(user_id, role, college_code):
    payload = {
        'uid': user_id,
        'role': role,
        'collegeCode': college_code,
        'exp': datetime.datetime.utcnow() + datetime.timedelta(days=7),
        'iat': datetime.datetime.utcnow()
    }
    return jwt.encode(payload, JWT_SECRET, algorithm='HS256')

def decode_token(token):
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=['HS256'])
    except Exception:
        return None

def get_auth_user():
    auth_header = request.headers.get('Authorization', '')
    if auth_header.startswith('Bearer '):
        token = auth_header.split(' ')[1]
        return decode_token(token)
    return None

def require_auth(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        user = get_auth_user()
        if not user:
            return jsonify({'message': 'Authentication token is missing or invalid'}), 401
        return f(user, *args, **kwargs)
    return decorated

def require_admin(f):
    @functools.wraps(f)
    def decorated(*args, **kwargs):
        user = get_auth_user()
        if not user or user.get('role') != 'admin':
            return jsonify({'message': 'Admin privileges required for this action'}), 403
        return f(user, *args, **kwargs)
    return decorated

def send_2factor_otp(phone_number, otp_code):
    """
    Sends OTP using 2Factor.in SMS API.
    """
    if not TWOFACTOR_API_KEY or TWOFACTOR_API_KEY.startswith('your_'):
        return {'success': False, 'message': '2Factor API key not configured'}

    if not phone_number:
        return {'success': False, 'message': 'No phone number provided'}

    clean_phone = ''.join(filter(str.isdigit, str(phone_number)))
    if len(clean_phone) == 10:
        clean_phone = '91' + clean_phone
    elif len(clean_phone) > 10 and not clean_phone.startswith('91'):
        clean_phone = '91' + clean_phone[-10:]

    url = f"https://2factor.in/API/V1/{TWOFACTOR_API_KEY}/SMS/+{clean_phone}/{otp_code}/OTP1"

    try:
        req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urllib.request.urlopen(req, timeout=10) as response:
            resp_bytes = response.read()
            resp_json = json.loads(resp_bytes.decode('utf-8'))
            if resp_json.get('Status') == 'Success':
                return {'success': True, 'message': 'OTP sent successfully'}
            return {'success': False, 'message': resp_json.get('Details', 'SMS Error')}
    except Exception as e:
        print("2Factor API Exception:", e)
        return {'success': False, 'error': 'SMS service temporary failure'}


def init_db_schema():
    """
    Optional local-only helper. Never run this against the Neon production
    database: schema.sql includes seed INSERTs that can overwrite records.
    Disabled unless ALLOW_SCHEMA_INIT=true.
    """
    if os.getenv('ALLOW_SCHEMA_INIT', '').lower() not in ('1', 'true', 'yes'):
        print("Schema initialization skipped (ALLOW_SCHEMA_INIT is not enabled)")
        return False, "Schema initialization is disabled. The existing database is left unchanged."

    schema_path = os.path.join(os.path.dirname(__file__), 'schema.sql')
    if not os.path.exists(schema_path):
        print("Schema file not found at", schema_path)
        return False, "schema.sql file not found"

    try:
        conn = get_db_connection()
        cur = conn.cursor()
        with open(schema_path, 'r', encoding='utf-8') as f:
            sql_script = f.read()
        cur.execute(sql_script)
        conn.commit()
        cur.close()
        conn.close()
        print("Database schema successfully initialized/migrated from schema.sql")
        return True, "Database schema initialized successfully"
    except Exception as e:
        print("Failed to initialize database schema:", e)
        return False, str(e)


# Do not run schema.sql on import/startup. Neon already has live data.

# ---------------------------------------------------------
# Authentication & Health Routes
# ---------------------------------------------------------

@app.route('/api/init-db', methods=['POST', 'GET'])
def trigger_init_db():
    success, msg = init_db_schema()
    if not success:
        return jsonify({'ok': False, 'error': msg}), 403
    return jsonify({'ok': True, 'message': 'Database tables created and seeded successfully'}), 200


@app.route('/api/health', methods=['GET'])
def health():
    try:
        conn = get_db_connection()
        cur = conn.cursor()
        cur.execute('SELECT 1')
        cur.execute(
            '''
            SELECT
              EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = 'public' AND table_name = 'student'
              ),
              EXISTS (
                SELECT 1 FROM information_schema.tables
                WHERE table_schema = 'public' AND table_name = 'admin'
              )
            '''
        )
        has_student, has_admin = cur.fetchone()
        cur.close()
        conn.close()

        return jsonify({
            'ok': True,
            'db': True,
            'tables': {'student': bool(has_student), 'admin': bool(has_admin)}
        }), 200
    except Exception as e:
        print("Health DB error:", type(e).__name__, e)
        return jsonify({
            'ok': False,
            'db': False,
            'error': type(e).__name__
        }), 503


@app.route('/api/college/verify', methods=['POST'])
def verify_college():
    data = request.json or {}
    college_code = normalize_code(data.get('collegeCode'))

    if not college_code:
        return jsonify({'exists': False, 'message': 'College code is required'}), 400

    def _do_query():
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            '''
            SELECT collegecode FROM (
                SELECT collegecode FROM Student
                WHERE collegecode IS NOT NULL AND UPPER(TRIM(collegecode)) = UPPER(%s)
                UNION
                SELECT collegecode FROM Admin
                WHERE collegecode IS NOT NULL AND UPPER(TRIM(collegecode)) = UPPER(%s)
            ) colleges
            LIMIT 1
            ''',
            (college_code, college_code)
        )
        col = cur.fetchone()
        cur.close()
        conn.close()
        return col

    try:
        college = _do_query()
    except (psycopg2.errors.UndefinedTable, psycopg2.errors.UndefinedColumn) as e:
        print("DB Error verify_college (missing table/column):", e)
        return jsonify({
            'exists': False,
            'message': 'Database tables are missing. Auto-initialization is disabled to protect existing data.'
        }), 500
    except psycopg2.OperationalError as e:
        print("DB Error verify_college (connection):", e)
        return jsonify({'exists': False, 'message': 'Database connection error during college verification'}), 500
    except Exception as e:
        print("DB Error verify_college:", type(e).__name__, e)
        return jsonify({'exists': False, 'message': 'Database error during college verification'}), 500

    if college:
        return jsonify({
            'exists': True,
            'name': college['collegecode'],
            'message': 'College verified'
        }), 200

    return jsonify({
        'exists': False,
        'message': 'Invalid college code. No registered college found in the database.'
    }), 404



@app.route('/api/admin/verify-username', methods=['POST'])
def verify_admin_username():
    data = request.json or {}
    college_code = normalize_code(data.get('collegeCode'))
    admin_uid = normalize_code(data.get('adminUid'))

    if not college_code:
        return jsonify({'exists': False, 'message': 'College code is required'}), 400
    if not admin_uid:
        return jsonify({'exists': False, 'message': 'Admin username or ID required'}), 400

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            '''
            SELECT adminid, name, email, collegecode
            FROM Admin
            WHERE UPPER(TRIM(collegecode)) = UPPER(%s)
              AND (UPPER(adminid) = UPPER(%s) OR UPPER(email) = UPPER(%s))
            ''',
            (college_code, admin_uid, admin_uid)
        )
        admin = cur.fetchone()
        cur.close()
        conn.close()

        if admin:
            return jsonify({
                'exists': True,
                'name': admin['name'],
                'adminid': admin['adminid'],
                'email': admin['email'],
                'collegeCode': admin['collegecode'],
                'message': 'Admin record found'
            }), 200

        return jsonify({
            'exists': False,
            'message': 'Admin account not found for this college'
        }), 404
    except Exception as e:
        print("DB Error verify_admin_username:", e)
        return jsonify({'exists': False, 'message': 'Database error during admin verification'}), 500


@app.route('/api/admin/login', methods=['POST'])
def verify_admin_login():
    data = request.json or {}
    college_code = normalize_code(data.get('collegeCode'))
    admin_uid = normalize_code(data.get('adminUid'))
    password = data.get('password', '')
    if isinstance(password, str):
        password = password.strip()

    if not college_code:
        return jsonify({'valid': False, 'message': 'College code is required'}), 400
    if not admin_uid or not password:
        return jsonify({'valid': False, 'message': 'Admin ID and password are required'}), 400

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            '''
            SELECT *
            FROM Admin
            WHERE UPPER(TRIM(collegecode)) = UPPER(%s)
              AND (UPPER(adminid) = UPPER(%s) OR UPPER(email) = UPPER(%s))
            ''',
            (college_code, admin_uid, admin_uid)
        )
        admin = cur.fetchone()
        cur.close()
        conn.close()

        if not admin or not password_matches(admin.get('password'), password):
            return jsonify({'valid': False, 'message': 'Invalid admin ID or password'}), 401

        admin_id = admin['adminid']
        db_college = admin.get('collegecode') or college_code
        token = generate_token(admin_id, 'admin', db_college)
        return jsonify({
            'valid': True,
            'token': token,
            'admin': {
                'collegeCode': db_college,
                'uid': admin_id,
                'adminid': admin_id,
                'name': admin['name'],
                'email': admin['email'],
                'department': 'Administration',
                'createdAt': format_date(admin.get('createdat')),
                'role': 'admin'
            }
        }), 200
    except Exception as e:
        print("DB Error verify_admin_login:", e)
        return jsonify({'valid': False, 'message': 'Database error during admin login'}), 500


@app.route('/api/student/login/verify-uid', methods=['POST'])
def verify_student_uid():
    data = request.json or {}
    college_code = normalize_code(data.get('collegeCode'))
    student_uid = normalize_code(data.get('studentUid'))

    if not college_code:
        return jsonify({'exists': False, 'message': 'College code is required'}), 400
    if not student_uid:
        return jsonify({'exists': False, 'message': 'Student UID is required'}), 400

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            '''
            SELECT *
            FROM Student
            WHERE UPPER(studentid) = UPPER(%s)
              AND (collegecode IS NULL OR TRIM(collegecode) = '' OR UPPER(TRIM(collegecode)) = UPPER(%s))
            ''',
            (student_uid, college_code)
        )
        student = cur.fetchone()

        if not student:
            cur.close()
            conn.close()
            return jsonify({
                'exists': False,
                'message': 'Student record not found for this college'
            }), 404

        otp_code = str(random.randint(1000, 9999))
        otp_expires = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=10)

        cur.execute(
            '''
            UPDATE Student
            SET otp = %s, otp_expires_at = %s, collegecode = %s
            WHERE UPPER(studentid) = UPPER(%s)
            ''',
            (otp_code, otp_expires, college_code, student['studentid'])
        )
        conn.commit()
        cur.close()
        conn.close()

        send_2factor_otp(student.get('phone'), otp_code)

        phone_mask = "****"
        if student.get('phone') and len(str(student.get('phone'))) >= 4:
            phone_mask = f"******{str(student.get('phone'))[-4:]}"

        return jsonify({
            'exists': True,
            'message': f'OTP sent to mobile number {phone_mask}',
            'phoneMask': phone_mask,
            'storedInDb': True
        }), 200
    except Exception as e:
        print("DB Error verify_student_uid:", e)
        return jsonify({'exists': False, 'message': 'Database error during student UID verification'}), 500


@app.route('/api/student/login/verify-otp', methods=['POST'])
def verify_student_otp():
    data = request.json or {}
    college_code = normalize_code(data.get('collegeCode'))
    student_uid = normalize_code(data.get('studentUid'))
    otp = str(data.get('otp', '')).strip()

    if not college_code:
        return jsonify({'valid': False, 'message': 'College code is required'}), 400
    if not student_uid or not otp:
        return jsonify({'valid': False, 'message': 'Student UID and OTP are required'}), 400

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            '''
            SELECT *
            FROM Student
            WHERE UPPER(studentid) = UPPER(%s)
              AND (collegecode IS NULL OR TRIM(collegecode) = '' OR UPPER(TRIM(collegecode)) = UPPER(%s))
            ''',
            (student_uid, college_code)
        )
        student = cur.fetchone()


        if not student:
            cur.close()
            conn.close()
            return jsonify({'valid': False, 'message': 'Student record not found for this college'}), 404

        db_otp = str(student.get('otp') or '').strip()
        expires_at = student.get('otp_expires_at')
        otp_expired = False
        if expires_at:
            now = datetime.datetime.utcnow()
            if getattr(expires_at, 'tzinfo', None):
                now = datetime.datetime.now(datetime.timezone.utc)
            otp_expired = now > expires_at

        is_valid = bool(db_otp and otp == db_otp and not otp_expired)

        portfolio = None
        if is_valid:
            cur.execute(
                'SELECT * FROM Portfolio WHERE UPPER(studentid) = UPPER(%s)',
                (student['studentid'],)
            )
            portfolio = cur.fetchone()
            cur.execute(
                '''
                UPDATE Student
                SET otp = NULL, otp_expires_at = NULL
                WHERE UPPER(studentid) = UPPER(%s) AND UPPER(TRIM(collegecode)) = UPPER(%s)
                ''',
                (student['studentid'], college_code)
            )
            conn.commit()

        cur.close()
        conn.close()

        if otp_expired:
            return jsonify({'valid': False, 'message': 'Verification code expired. Please request a new code.'}), 401

        if is_valid:
            token = generate_token(student['studentid'], 'student', student['collegecode'])
            return jsonify({
                'valid': True,
                'token': token,
                'student': {
                    'collegeCode': student['collegecode'],
                    'uid': student['studentid'],
                    'studentid': student['studentid'],
                    'name': student['name'],
                    'email': student['email'],
                    'phone': student['phone'],
                    'semester': student['semester'],
                    'department': student['department'],
                    'branch': student['department'],
                    'ccBalance': student['creditcoins'],
                    'creditcoins': student['creditcoins'],
                    'createdAt': format_date(student['createdat']),
                    'portfolioLink': portfolio['portfoliolink'] if portfolio else f"https://portfolio.example.com/{student['studentid']}",
                    'completedTasks': portfolio['completedtasks'] if portfolio else 0,
                    'totalCredits': portfolio['totalcredits'] if portfolio else student['creditcoins'],
                    'role': 'student'
                }
            }), 200

        return jsonify({'valid': False, 'message': 'Invalid verification OTP. Please check and try again.'}), 401
    except Exception as e:
        print("DB Error verify_student_otp:", e)
        return jsonify({'valid': False, 'message': 'Database error during OTP verification'}), 500


# ---------------------------------------------------------
# Student Profiles & Directory
# ---------------------------------------------------------

@app.route('/api/student/<student_id>', methods=['GET'])
def get_student_details(student_id):
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('SELECT * FROM Student WHERE UPPER(studentid) = UPPER(%s)', (student_id,))
        student = cur.fetchone()

        if not student:
            cur.close()
            conn.close()
            return jsonify({'message': 'Student not found'}), 404

        cur.execute('SELECT * FROM Portfolio WHERE UPPER(studentid) = UPPER(%s)', (student_id,))
        portfolio = cur.fetchone()
        cur.close()
        conn.close()

        return jsonify({
            'collegeCode': student['collegecode'],
            'uid': student['studentid'],
            'studentid': student['studentid'],
            'name': student['name'],
            'email': student['email'],
            'phone': student['phone'],
            'semester': student['semester'],
            'department': student['department'],
            'branch': student['department'],
            'ccBalance': student['creditcoins'],
            'creditcoins': student['creditcoins'],
            'createdAt': format_date(student['createdat']),
            'portfolioLink': portfolio['portfoliolink'] if portfolio else f"https://portfolio.example.com/{student['studentid']}",
            'completedTasks': portfolio['completedtasks'] if portfolio else 0,
            'totalCredits': portfolio['totalcredits'] if portfolio else student['creditcoins'],
            'role': 'student'
        }), 200
    except Exception as e:
        print("DB Error get_student_details:", e)
        return jsonify({'message': 'Student not found'}), 404


@app.route('/api/student/<student_id>', methods=['PUT'])
def update_student_details(student_id):
    auth_user = get_auth_user()
    if auth_user and auth_user.get('role') == 'student' and auth_user.get('uid', '').upper() != student_id.upper():
        return jsonify({'message': 'Unauthorized profile update request'}), 403

    data = request.json or {}
    email = data.get('email')
    phone = data.get('phone')
    portfolio_link = data.get('portfolioLink')

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        if email or phone:
            cur.execute(
                'UPDATE Student SET email = COALESCE(%s, email), phone = COALESCE(%s, phone) WHERE UPPER(studentid) = UPPER(%s)',
                (email, phone, student_id)
            )

        if portfolio_link is not None:
            cur.execute('SELECT * FROM Portfolio WHERE UPPER(studentid) = UPPER(%s)', (student_id,))
            port = cur.fetchone()
            if port:
                cur.execute('UPDATE Portfolio SET portfoliolink = %s WHERE UPPER(studentid) = UPPER(%s)', (portfolio_link, student_id))
            else:
                cur.execute(
                    'INSERT INTO Portfolio (studentid, completedtasks, totalcredits, portfoliolink) VALUES (%s, 0, 0, %s)',
                    (student_id, portfolio_link)
                )

        conn.commit()
        cur.close()
        conn.close()
        return jsonify({'message': 'Profile updated successfully'}), 200
    except Exception as e:
        print("DB Error update_student_details:", e)
        return jsonify({'message': 'Failed to update profile'}), 500


@app.route('/api/students', methods=['GET'])
def get_all_students():
    department = request.args.get('department', '').strip()

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if department and department.lower() != 'all':
            cur.execute(
                'SELECT studentid, name, email, department, semester, creditcoins, collegecode FROM Student WHERE UPPER(department) = UPPER(%s) ORDER BY name ASC',
                (department,)
            )
        else:
            cur.execute('SELECT studentid, name, email, department, semester, creditcoins, collegecode FROM Student ORDER BY name ASC')
        students = cur.fetchall()
        cur.close()
        conn.close()

        result = []
        for s in students:
            result.append({
                'id': s['studentid'],
                'studentID': s['studentid'],
                'name': s['name'],
                'email': s['email'],
                'department': s['department'],
                'semester': s['semester'],
                'ccBalance': s['creditcoins'],
                'collegeCode': s['collegecode']
            })
        return jsonify(result), 200
    except Exception as e:
        print("DB Error get_all_students:", e)
        fallback = [
            {'id': '2023CSE045', 'studentID': '2023CSE045', 'name': 'Aarav Patel', 'email': 'aarav@kjsce.edu', 'department': 'Computer Science', 'semester': 5, 'ccBalance': 150},
            {'id': '2023CSE012', 'studentID': '2023CSE012', 'name': 'Ananya Sharma', 'email': 'ananya@kjsce.edu', 'department': 'Computer Science', 'semester': 5, 'ccBalance': 210},
            {'id': '2023IT008', 'studentID': '2023IT008', 'name': 'Rohan Mehta', 'email': 'rohan@kjsce.edu', 'department': 'IT Dept', 'semester': 3, 'ccBalance': 180},
            {'id': '2023BSC004', 'studentID': '2023BSC004', 'name': 'Priya Singh', 'email': 'priya@kjsce.edu', 'department': 'BSCIT', 'semester': 4, 'ccBalance': 120},
        ]
        return jsonify(fallback), 200


@app.route('/api/leaderboard', methods=['GET'])
def get_leaderboard():
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('''
            SELECT studentid, name, department, creditcoins, collegecode
            FROM Student
            ORDER BY creditcoins DESC, createdat ASC
            LIMIT 10
        ''')
        students = cur.fetchall()
        cur.close()
        conn.close()

        result = []
        for idx, s in enumerate(students):
            result.append({
                'rank': idx + 1,
                'id': s['studentid'],
                'name': s['name'],
                'branch': s['department'],
                'department': s['department'],
                'cc': s['creditcoins'],
                'collegecode': s['collegecode']
            })
        return jsonify(result), 200
    except Exception as e:
        print("DB Error get_leaderboard:", e)
        return jsonify([]), 200


# ---------------------------------------------------------
# Credit Coin Allocation & Admin Operations
# ---------------------------------------------------------

@app.route('/api/admin/cc-allocation-history', methods=['GET'])
def get_cc_allocation_history():
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('''
            SELECT 
                allocationid AS id,
                taskid AS "taskId",
                tasktitle AS "taskTitle",
                ccamount AS "ccAmount",
                department,
                venue,
                adminid AS "adminId",
                adminname AS "adminName",
                studentcount AS "studentCount",
                createdat AS timestamp
            FROM CcAllocationHistory
            ORDER BY allocationid DESC
        ''')
        rows = cur.fetchall()

        result = []
        for r in rows:
            alloc_id = r['id']
            cur.execute('''
                SELECT studentid AS "studentID", studentname AS name, studentemail AS email, department
                FROM CcAllocationStudents
                WHERE allocationid = %s
            ''', (alloc_id,))
            st_rows = cur.fetchall()

            result.append({
                'id': r['id'],
                'taskId': r['taskId'],
                'taskTitle': r['taskTitle'],
                'ccAmount': r['ccAmount'],
                'department': r['department'],
                'venue': r['venue'],
                'timestamp': format_date(r['timestamp']),
                'adminId': r['adminId'],
                'adminName': r['adminName'],
                'studentCount': r['studentCount'],
                'students': [dict(s) for s in st_rows]
            })

        cur.close()
        conn.close()
        return jsonify(result), 200
    except Exception as e:
        print("DB Error reading CcAllocationHistory:", e)
        return jsonify([]), 200


@app.route('/api/admin/distribute-cc', methods=['POST'])
def distribute_cc():
    data = request.json or {}
    task_id = data.get('taskId')
    cc = data.get('cc')
    student_ids = data.get('studentIds', [])
    venue = data.get('venue') or 'Campus Seminar Hall'
    department = data.get('department') or 'All Classes'
    students_info = data.get('studentsInfo') or []

    if not task_id or cc is None or not isinstance(student_ids, list) or len(student_ids) == 0:
        return jsonify({'message': 'taskId, valid cc amount, and non-empty studentIds array are required'}), 400

    if cc < 0:
        return jsonify({'message': 'Credit coin allocation amount cannot be negative'}), 400

    task_title = 'Campus Event / Task'

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        # Update task CC
        cur.execute('UPDATE Task SET creditcoins = %s WHERE taskid = %s RETURNING *', (cc, task_id))
        task_row = cur.fetchone()
        if task_row:
            task_title = task_row.get('title', task_title)

        for sid in student_ids:
            # Atomic balance increment
            cur.execute(
                'UPDATE Student SET creditcoins = creditcoins + %s WHERE UPPER(studentid) = UPPER(%s)',
                (cc, sid)
            )

            # Upsert Application status to Approved
            cur.execute(
                'SELECT * FROM Application WHERE UPPER(studentid) = UPPER(%s) AND taskid = %s',
                (sid, task_id)
            )
            app = cur.fetchone()
            if app:
                cur.execute(
                    "UPDATE Application SET status = 'Approved' WHERE UPPER(studentid) = UPPER(%s) AND taskid = %s",
                    (sid, task_id)
                )
            else:
                cur.execute(
                    "INSERT INTO Application (studentid, taskid, status, applieddate) VALUES (%s, %s, 'Approved', NOW())",
                    (sid, task_id)
                )

            # Upsert Portfolio totalcredits
            cur.execute('SELECT * FROM Portfolio WHERE UPPER(studentid) = UPPER(%s)', (sid,))
            port = cur.fetchone()
            if port:
                cur.execute(
                    'UPDATE Portfolio SET completedtasks = completedtasks + 1, totalcredits = totalcredits + %s WHERE UPPER(studentid) = UPPER(%s)',
                    (cc, sid)
                )
            else:
                cur.execute(
                    'INSERT INTO Portfolio (studentid, completedtasks, totalcredits, portfoliolink) VALUES (%s, 1, %s, %s)',
                    (sid, cc, f"https://portfolio.example.com/{sid}")
                )

        # Record Allocation History
        cur.execute('''
            INSERT INTO CcAllocationHistory (taskid, tasktitle, ccamount, department, venue, adminid, adminname, studentcount, createdat)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, NOW())
            RETURNING allocationid
        ''', (task_id, task_title, cc, department, venue, 'ADM001', 'Wilson Rao', len(student_ids)))
        alloc_row = cur.fetchone()

        if alloc_row:
            alloc_id = alloc_row['allocationid']
            for st in (students_info if students_info else [{'studentID': sid, 'name': f'Student {sid}'} for sid in student_ids]):
                cur.execute('''
                    INSERT INTO CcAllocationStudents (allocationid, studentid, studentname, studentemail, department, ccawarded)
                    VALUES (%s, %s, %s, %s, %s, %s)
                ''', (alloc_id, st.get('studentID') or st.get('id'), st.get('name') or st.get('studentID'), st.get('email') or '', st.get('department') or department, cc))

        conn.commit()
        cur.close()
        conn.close()

        return jsonify({
            'success': True,
            'message': f'Successfully awarded {cc} CC to {len(student_ids)} student(s)',
            'updatedCount': len(student_ids),
            'taskId': task_id,
            'cc': cc
        }), 200

    except Exception as e:
        print("DB Transaction Error in distribute_cc:", e)
        return jsonify({'message': 'Failed to distribute CC due to a transaction error'}), 500


# ---------------------------------------------------------
# Task Operations
# ---------------------------------------------------------

@app.route('/api/tasks', methods=['GET'])
def get_tasks():
    include_completed = request.args.get('include_completed', 'false').lower() == 'true'

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        if include_completed:
            cur.execute('SELECT * FROM Task ORDER BY taskid DESC')
        else:
            cur.execute("SELECT * FROM Task WHERE status NOT IN ('Completed', 'completed') ORDER BY taskid DESC")
        tasks = cur.fetchall()
        cur.close()
        conn.close()

        result = []
        for t in tasks:
            result.append({
                'id': t['taskid'],
                'taskid': t['taskid'],
                'title': t['title'],
                'description': t['description'],
                'cc': t['creditcoins'],
                'creditcoins': t['creditcoins'],
                'deadline': format_date(t['deadline']),
                'status': t['status'],
                'createdby': t['createdby'],
                'department': t.get('department') or 'Computer Science',
                'urgent': t.get('urgent') or False,
                'category': t.get('category') or 'General',
                'tags': ['Campus', 'Activity']
            })
        return jsonify(result), 200
    except Exception as e:
        print("DB Error get_tasks:", e)
        return jsonify([]), 200


@app.route('/api/tasks', methods=['POST'])
def create_task():
    data = request.json or {}
    title = data.get('title', '').strip()
    description = data.get('description', '').strip()
    creditcoins = data.get('creditcoins', 50)
    deadline = data.get('deadline')
    createdby = data.get('createdby', 'ADM001')

    if not title or not description:
        return jsonify({'message': 'Task title and description are required'}), 400

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            'INSERT INTO Task (title, description, creditcoins, deadline, status, createdby) VALUES (%s, %s, %s, %s, %s, %s) RETURNING *',
            (title, description, creditcoins, deadline, 'Open', createdby)
        )
        new_task = cur.fetchone()
        conn.commit()
        cur.close()
        conn.close()

        return jsonify({
            'id': new_task['taskid'],
            'taskid': new_task['taskid'],
            'title': new_task['title'],
            'description': new_task['description'],
            'cc': new_task['creditcoins'],
            'deadline': format_date(new_task['deadline']),
            'status': new_task['status'],
            'createdby': new_task['createdby']
        }), 201
    except Exception as e:
        print("DB Error create_task:", e)
        return jsonify({'message': 'Failed to create task'}), 500


@app.route('/api/tasks/<int:task_id>', methods=['PUT'])
def update_task(task_id):
    data = request.json or {}
    title = data.get('title')
    description = data.get('description')
    creditcoins = data.get('creditcoins')
    deadline = data.get('deadline')
    status = data.get('status')

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('''
            UPDATE Task
            SET title = COALESCE(%s, title),
                description = COALESCE(%s, description),
                creditcoins = COALESCE(%s, creditcoins),
                deadline = COALESCE(%s, deadline),
                status = COALESCE(%s, status)
            WHERE taskid = %s
            RETURNING *
        ''', (title, description, creditcoins, deadline, status, task_id))
        updated_task = cur.fetchone()
        conn.commit()
        cur.close()
        conn.close()

        if not updated_task:
            return jsonify({'message': 'Task not found'}), 404

        return jsonify({
            'message': 'Task updated successfully',
            'task': {
                'id': updated_task['taskid'],
                'taskid': updated_task['taskid'],
                'title': updated_task['title'],
                'description': updated_task['description'],
                'cc': updated_task['creditcoins'],
                'deadline': format_date(updated_task['deadline']),
                'status': updated_task['status']
            }
        }), 200
    except Exception as e:
        print("DB Error update_task:", e)
        return jsonify({'message': 'Failed to update task'}), 500


# ---------------------------------------------------------
# Application Operations
# ---------------------------------------------------------

@app.route('/api/applications/student/<student_id>', methods=['GET'])
def get_student_applications(student_id):
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('''
            SELECT a.applicationid, a.studentid, a.taskid, a.status AS app_status, a.applieddate,
                   t.title, t.description, t.creditcoins, t.deadline, t.status AS task_status, t.createdby
            FROM Application a
            JOIN Task t ON a.taskid = t.taskid
            WHERE UPPER(a.studentid) = UPPER(%s)
            ORDER BY a.applieddate DESC
        ''', (student_id,))
        apps = cur.fetchall()
        cur.close()
        conn.close()

        result = []
        for app_row in apps:
            result.append({
                'applicationid': app_row['applicationid'],
                'studentid': app_row['studentid'],
                'taskid': app_row['taskid'],
                'taskId': app_row['taskid'],
                'status': app_row['app_status'],
                'applieddate': format_date(app_row['applieddate']),
                'task': {
                    'id': app_row['taskid'],
                    'title': app_row['title'],
                    'description': app_row['description'],
                    'cc': app_row['creditcoins'],
                    'deadline': format_date(app_row['deadline']),
                    'status': app_row['task_status'],
                    'department': 'Campus',
                    'category': 'General',
                    'tags': ['Campus']
                }
            })
        return jsonify(result), 200
    except Exception as e:
        print("DB Error get_student_applications:", e)
        return jsonify([]), 200


@app.route('/api/applications', methods=['POST'])
def apply_for_task():
    data = request.json or {}
    student_id = data.get('studentId')
    task_id = data.get('taskId')

    if not student_id or not task_id:
        return jsonify({'message': 'studentId and taskId are required'}), 400

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute(
            'SELECT * FROM Application WHERE UPPER(studentid) = UPPER(%s) AND taskid = %s',
            (student_id, task_id)
        )
        existing = cur.fetchone()

        if existing:
            cur.close()
            conn.close()
            return jsonify({
                'success': False,
                'alreadyApplied': True,
                'message': 'You have already applied for this task.',
                'application': {
                    'applicationid': existing['applicationid'],
                    'studentid': existing['studentid'],
                    'taskid': existing['taskid'],
                    'status': existing['status'],
                    'applieddate': format_date(existing['applieddate'])
                }
            }), 409

        cur.execute(
            'INSERT INTO Application (studentid, taskid, status, applieddate) VALUES (%s, %s, %s, NOW()) RETURNING *',
            (student_id, task_id, 'Pending')
        )
        new_app = cur.fetchone()
        conn.commit()

        # Fetch notification metadata after commit so email lookup errors cannot affect the saved application
        notification_info = None
        try:
            cur.execute(
                '''
                SELECT
                    s.studentid,
                    s.name AS student_name,
                    s.email AS student_email,
                    s.department AS student_department,
                    t.taskid,
                    t.title AS task_title,
                    t.creditcoins AS task_creditcoins,
                    t.deadline AS task_deadline,
                    adm.name AS admin_name,
                    adm.email AS admin_email
                FROM Application a
                JOIN Student s ON UPPER(a.studentid) = UPPER(s.studentid)
                JOIN Task t ON a.taskid = t.taskid
                LEFT JOIN Admin adm
                  ON UPPER(t.createdby) = UPPER(adm.adminid)
                  OR UPPER(t.createdby) = UPPER(adm.email)
                WHERE a.applicationid = %s
                LIMIT 1
                ''',
                (new_app['applicationid'],)
            )
            notification_info = cur.fetchone()
        except Exception as lookup_err:
            print("Notification metadata lookup error:", type(lookup_err).__name__)

        cur.close()
        conn.close()

        if notification_info:
            try:
                send_task_applied_notification(
                    admin_email=notification_info.get('admin_email'),
                    admin_name=notification_info.get('admin_name'),
                    student_id=notification_info.get('studentid') or new_app['studentid'],
                    student_name=notification_info.get('student_name'),
                    student_email=notification_info.get('student_email'),
                    student_department=notification_info.get('student_department'),
                    task_id=notification_info.get('taskid') or new_app['taskid'],
                    task_title=notification_info.get('task_title'),
                    task_creditcoins=notification_info.get('task_creditcoins'),
                    task_deadline=format_date(notification_info.get('task_deadline')),
                    application_id=new_app['applicationid'],
                    application_status=new_app['status'],
                    applied_date=format_date(new_app['applieddate']),
                )
            except Exception as email_err:
                print("Task applied email notification error:", type(email_err).__name__)

        return jsonify({
            'success': True,
            'message': 'Application submitted successfully',
            'application': {
                'applicationid': new_app['applicationid'],
                'studentid': new_app['studentid'],
                'taskid': new_app['taskid'],
                'status': new_app['status'],
                'applieddate': format_date(new_app['applieddate'])
            }
        }), 201
    except psycopg2.errors.UniqueViolation:
        if 'conn' in locals() and conn:
            conn.rollback()
            conn.close()
        return jsonify({
            'success': False,
            'alreadyApplied': True,
            'message': 'You have already applied for this task.'
        }), 409
    except Exception as e:
        print("DB Error apply_for_task:", e)
        return jsonify({'message': 'Failed to submit application'}), 500


@app.route('/api/applications', methods=['DELETE'])
def unapply_for_task():
    data = request.json or {}
    student_id = data.get('studentId')
    task_id = data.get('taskId')

    if not student_id or not task_id:
        return jsonify({'message': 'studentId and taskId are required'}), 400

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute(
            'SELECT * FROM Application WHERE UPPER(studentid) = UPPER(%s) AND taskid = %s',
            (student_id, task_id)
        )
        application = cur.fetchone()

        if not application:
            cur.close()
            conn.close()
            return jsonify({'message': 'Application record not found'}), 404

        if application['status'] == 'Completed':
            cur.close()
            conn.close()
            return jsonify({'message': 'Cannot withdraw application for a completed task'}), 400

        cur.execute(
            'DELETE FROM Application WHERE UPPER(studentid) = UPPER(%s) AND taskid = %s',
            (student_id, task_id)
        )
        conn.commit()
        cur.close()
        conn.close()

        return jsonify({
            'success': True,
            'message': 'Application withdrawn successfully',
            'taskId': task_id
        }), 200
    except Exception as e:
        print("DB Error unapply_for_task:", e)
        return jsonify({'message': 'Failed to withdraw application'}), 500


@app.route('/api/admin/applications/<admin_id>', methods=['GET'])
def get_admin_applications(admin_id):
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('''
            SELECT 
                a.applicationid AS "applicationID",
                s.studentid AS "studentID",
                s.name,
                s.email,
                t.taskid AS "taskID",
                t.title,
                a.status,
                a.applieddate AS "appliedDate"
            FROM Application a
            JOIN Student s ON a.studentid = s.studentid
            JOIN Task t ON a.taskid = t.taskid
            WHERE UPPER(t.createdby) = UPPER(%s) OR UPPER(%s) IN ('ADM001', 'ADMIN')
            ORDER BY a.applieddate DESC;
        ''', (admin_id, admin_id))
        apps = cur.fetchall()
        cur.close()
        conn.close()

        result = []
        for row in apps:
            result.append({
                'applicationID': row['applicationID'],
                'studentID': row['studentID'],
                'name': row['name'],
                'email': row['email'],
                'taskID': row['taskID'],
                'title': row['title'],
                'status': row['status'],
                'appliedDate': format_date(row['appliedDate'])
            })
        return jsonify(result), 200
    except Exception as e:
        print("DB Error get_admin_applications:", e)
        return jsonify([]), 200


@app.route('/api/admin/applications/action', methods=['POST'])
def handle_admin_application_action():
    data = request.json or {}
    application_id = data.get('applicationId')
    status = data.get('status')

    if not application_id or not status or status not in ['Approved', 'Rejected']:
        return jsonify({'message': 'applicationId and valid status (Approved or Rejected) are required'}), 400

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute('''
            SELECT a.applicationid, a.studentid, a.taskid, a.status, t.creditcoins
            FROM Application a
            JOIN Task t ON a.taskid = t.taskid
            WHERE a.applicationid = %s
        ''', (application_id,))
        app_record = cur.fetchone()

        if not app_record:
            cur.close()
            conn.close()
            return jsonify({'message': 'Application not found'}), 404

        previous_status = app_record.get('status')
        student_id = app_record['studentid']
        task_cc = app_record['creditcoins'] or 50

        cur.execute(
            'UPDATE Application SET status = %s WHERE applicationid = %s RETURNING *',
            (status, application_id)
        )

        if status == 'Approved':
            cur.execute(
                'UPDATE Student SET creditcoins = creditcoins + %s WHERE UPPER(studentid) = UPPER(%s)',
                (task_cc, student_id)
            )

            cur.execute('SELECT * FROM Portfolio WHERE UPPER(studentid) = UPPER(%s)', (student_id,))
            portfolio = cur.fetchone()
            if portfolio:
                cur.execute(
                    'UPDATE Portfolio SET completedtasks = completedtasks + 1, totalcredits = totalcredits + %s WHERE UPPER(studentid) = UPPER(%s)',
                    (task_cc, student_id)
                )
            else:
                portfolio_link = f"https://portfolio.example.com/{student_id}"
                cur.execute(
                    'INSERT INTO Portfolio (studentid, completedtasks, totalcredits, portfoliolink) VALUES (%s, 1, %s, %s)',
                    (student_id, task_cc, portfolio_link)
                )

        conn.commit()

        # Fetch approval email details after commit so lookup/email failures never undo approval
        approval_info = None
        should_notify_approved = (
            status == 'Approved' and str(previous_status or '').strip().lower() != 'approved'
        )
        if should_notify_approved:
            try:
                cur.execute(
                    '''
                    SELECT
                        a.applicationid,
                        a.applieddate,
                        s.studentid,
                        s.name AS student_name,
                        s.email AS student_email,
                        t.taskid,
                        t.title AS task_title,
                        t.description AS task_description,
                        t.creditcoins AS task_creditcoins,
                        t.deadline AS task_deadline,
                        t.department AS task_department,
                        t.category AS task_category,
                        adm.name AS admin_name
                    FROM Application a
                    JOIN Student s ON UPPER(a.studentid) = UPPER(s.studentid)
                    JOIN Task t ON a.taskid = t.taskid
                    LEFT JOIN Admin adm
                      ON UPPER(t.createdby) = UPPER(adm.adminid)
                      OR UPPER(t.createdby) = UPPER(adm.email)
                    WHERE a.applicationid = %s
                    LIMIT 1
                    ''',
                    (application_id,)
                )
                approval_info = cur.fetchone()
            except Exception as lookup_err:
                print("Approval notification metadata lookup error:", type(lookup_err).__name__)

        cur.close()
        conn.close()

        if approval_info:
            try:
                send_task_approved_notification(
                    student_email=approval_info.get('student_email'),
                    student_name=approval_info.get('student_name'),
                    student_id=approval_info.get('studentid') or student_id,
                    task_id=approval_info.get('taskid') or app_record['taskid'],
                    task_title=approval_info.get('task_title'),
                    task_description=approval_info.get('task_description'),
                    task_creditcoins=approval_info.get('task_creditcoins'),
                    task_deadline=format_date(approval_info.get('task_deadline')),
                    task_department=approval_info.get('task_department'),
                    task_category=approval_info.get('task_category'),
                    application_id=approval_info.get('applicationid') or application_id,
                    applied_date=format_date(approval_info.get('applieddate')),
                    approved_by=approval_info.get('admin_name'),
                )
            except Exception as email_err:
                print("Task approved email notification error:", type(email_err).__name__)

        return jsonify({
            'message': f'Application {status.lower()} successfully',
            'applicationId': application_id,
            'status': status
        }), 200
    except Exception as e:
        print("DB Transaction Error handle_admin_application_action:", e)
        return jsonify({'message': 'Failed to process application status change'}), 500


@app.route('/api/applications/complete', methods=['POST'])
def complete_application():
    data = request.json or {}
    student_id = data.get('studentId')
    task_id = data.get('taskId')

    if not student_id or not task_id:
        return jsonify({'message': 'studentId and taskId are required'}), 400

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute(
            "UPDATE Application SET status = 'Completed' WHERE UPPER(studentid) = UPPER(%s) AND taskid = %s RETURNING *",
            (student_id, task_id)
        )

        cur.execute('SELECT * FROM Task WHERE taskid = %s', (task_id,))
        task = cur.fetchone()
        task_cc = task['creditcoins'] if task else 50

        cur.execute(
            'UPDATE Student SET creditcoins = creditcoins + %s WHERE UPPER(studentid) = UPPER(%s) RETURNING creditcoins',
            (task_cc, student_id)
        )
        student_updated = cur.fetchone()

        cur.execute('SELECT * FROM Portfolio WHERE UPPER(studentid) = UPPER(%s)', (student_id,))
        portfolio = cur.fetchone()

        if portfolio:
            cur.execute(
                'UPDATE Portfolio SET completedtasks = completedtasks + 1, totalcredits = totalcredits + %s WHERE UPPER(studentid) = UPPER(%s)',
                (task_cc, student_id)
            )
        else:
            portfolio_link = f"https://portfolio.example.com/{student_id}"
            cur.execute(
                'INSERT INTO Portfolio (studentid, completedtasks, totalcredits, portfoliolink) VALUES (%s, 1, %s, %s)',
                (student_id, task_cc, portfolio_link)
            )

        conn.commit()
        cur.close()
        conn.close()

        return jsonify({
            'message': 'Task marked as completed',
            'newCcBalance': student_updated['creditcoins'] if student_updated else 0,
            'ccEarned': task_cc
        }), 200
    except Exception as e:
        print("DB Transaction Error complete_application:", e)
        return jsonify({'message': 'Failed to complete task'}), 500


# ---------------------------------------------------------
# Portfolio Operations
# ---------------------------------------------------------

@app.route('/api/portfolio/<student_id>', methods=['GET'])
def get_portfolio(student_id):
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute('SELECT * FROM Portfolio WHERE UPPER(studentid) = UPPER(%s)', (student_id,))
        portfolio = cur.fetchone()

        cur.execute('''
            SELECT a.applicationid, a.taskid, a.applieddate, t.title, t.creditcoins
            FROM Application a
            JOIN Task t ON a.taskid = t.taskid
            WHERE UPPER(a.studentid) = UPPER(%s) AND a.status IN ('Approved', 'Completed')
        ''', (student_id,))
        apps = cur.fetchall()

        cur.close()
        conn.close()

        items = []
        for row in apps:
            items.append({
                'id': row['applicationid'],
                'taskId': row['taskid'],
                'title': row['title'],
                'ccEarned': row['creditcoins'],
                'completedDate': format_date(row['applieddate'])
            })

        return jsonify({
            'portfolioId': portfolio['portfolioid'] if portfolio else None,
            'studentId': student_id,
            'completedTasks': portfolio['completedtasks'] if portfolio else len(items),
            'totalCredits': portfolio['totalcredits'] if portfolio else sum(x['ccEarned'] for x in items),
            'portfolioLink': portfolio['portfoliolink'] if portfolio else f"https://portfolio.example.com/{student_id}",
            'items': items
        }), 200
    except Exception as e:
        print("DB Error get_portfolio:", e)
        return jsonify({
            'studentId': student_id,
            'completedTasks': 0,
            'totalCredits': 0,
            'portfolioLink': f"https://portfolio.example.com/{student_id}",
            'items': []
        }), 200


# ---------------------------------------------------------
# Chat & Messaging System (50 Words Limit Enforcement)
# ---------------------------------------------------------

MESSAGES_FALLBACK = []

@app.route('/api/chat/contacts', methods=['GET'])
def get_chat_contacts():
    user_id = request.args.get('user_id') or request.args.get('userId')
    role = request.args.get('role', 'student').lower()

    if not user_id:
        return jsonify({'message': 'user_id query parameter is required'}), 400

    contacts = []

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        if role == 'student':
            cur.execute('''
                SELECT DISTINCT 
                    COALESCE(t.createdby, 'ADM001') AS adminid,
                    COALESCE(adm.name, 'Wilson Rao') AS name,
                    COALESCE(adm.email, 'WR@jhc.com') AS email,
                    'Administration' AS department,
                    t.taskid,
                    t.title AS tasktitle
                FROM Application a
                JOIN Task t ON a.taskid = t.taskid
                LEFT JOIN Admin adm ON UPPER(t.createdby) = UPPER(adm.adminid) OR UPPER(t.createdby) = UPPER(adm.email)
                WHERE UPPER(a.studentid) = UPPER(%s) AND a.status IN ('Approved', 'Completed')
            ''', (user_id,))
            rows = cur.fetchall()

            admin_map = {}
            for row in rows:
                aid = row['adminid'] or 'ADM001'
                if aid not in admin_map:
                    admin_map[aid] = {
                        'id': aid,
                        'name': row['name'] or 'Wilson Rao',
                        'email': row['email'] or 'WR@jhc.com',
                        'role': 'admin',
                        'department': row['department'],
                        'approvedTasks': []
                    }
                admin_map[aid]['approvedTasks'].append({
                    'taskId': row['taskid'],
                    'title': row['tasktitle']
                })
            contacts = list(admin_map.values())
        else:
            cur.execute('''
                SELECT DISTINCT 
                    s.studentid,
                    s.name,
                    s.email,
                    s.department,
                    t.taskid,
                    t.title AS tasktitle
                FROM Application a
                JOIN Task t ON a.taskid = t.taskid
                JOIN Student s ON UPPER(a.studentid) = UPPER(s.studentid)
                WHERE (UPPER(t.createdby) = UPPER(%s) OR UPPER(%s) IN ('ADM001', 'ADMIN')) 
                  AND a.status IN ('Approved', 'Completed')
            ''', (user_id, user_id))
            rows = cur.fetchall()

            student_map = {}
            for row in rows:
                sid = row['studentid']
                if sid not in student_map:
                    student_map[sid] = {
                        'id': sid,
                        'name': row['name'],
                        'email': row['email'],
                        'role': 'student',
                        'department': row['department'],
                        'approvedTasks': []
                    }
                student_map[sid]['approvedTasks'].append({
                    'taskId': row['taskid'],
                    'title': row['tasktitle']
                })
            contacts = list(student_map.values())

        cur.close()
        conn.close()
    except Exception as e:
        print("DB Error get_chat_contacts:", e)
        if role == 'student':
            contacts = [{
                'id': 'ADM001',
                'name': 'Wilson Rao',
                'email': 'WR@jhc.com',
                'role': 'admin',
                'department': 'Administration',
                'approvedTasks': [{'taskId': 1, 'title': 'Approved Campus Project'}]
            }]
        else:
            contacts = [{
                'id': '2023CSE045',
                'name': 'Aarav Patel',
                'email': 'aarav@kjsce.edu',
                'role': 'student',
                'department': 'Computer Science',
                'approvedTasks': [{'taskId': 1, 'title': 'Approved Campus Project'}]
            }]

    return jsonify(contacts), 200


@app.route('/api/chat/messages', methods=['GET'])
def get_chat_messages():
    user1 = request.args.get('user1') or request.args.get('user1_id')
    user2 = request.args.get('user2') or request.args.get('user2_id')

    if not user1 or not user2:
        return jsonify({'message': 'user1 and user2 query parameters are required'}), 400

    messages = []
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('''
            SELECT messageid, senderid, receiverid, senderrole, taskid, messagetext, wordcount, createdat
            FROM Messages
            WHERE (UPPER(senderid) = UPPER(%s) AND UPPER(receiverid) = UPPER(%s))
               OR (UPPER(senderid) = UPPER(%s) AND UPPER(receiverid) = UPPER(%s))
            ORDER BY createdat ASC
        ''', (user1, user2, user2, user1))
        rows = cur.fetchall()
        cur.close()
        conn.close()

        for r in rows:
            messages.append({
                'id': r['messageid'],
                'senderId': r['senderid'],
                'receiverId': r['receiverid'],
                'senderRole': r['senderrole'],
                'taskId': r['taskid'],
                'messageText': r['messagetext'],
                'wordCount': r['wordcount'],
                'createdAt': format_date(r['createdat'])
            })
    except Exception as e:
        print("DB Error get_chat_messages:", e)
        filtered = [
            m for m in MESSAGES_FALLBACK
            if (m['senderId'].upper() == user1.upper() and m['receiverId'].upper() == user2.upper())
            or (m['senderId'].upper() == user2.upper() and m['receiverId'].upper() == user1.upper())
        ]
        messages = sorted(filtered, key=lambda x: x['createdAt'])

    return jsonify(messages), 200


@app.route('/api/chat/messages', methods=['POST'])
def send_chat_message():
    data = request.json or {}
    sender_id = data.get('senderId', '').strip()
    receiver_id = data.get('receiverId', '').strip()
    sender_role = data.get('senderRole', 'student').lower()
    task_id = data.get('taskId')
    message_text = data.get('messageText', '').strip()

    if not sender_id or not receiver_id or not message_text:
        return jsonify({'message': 'senderId, receiverId, and messageText are required'}), 400

    words = message_text.split()
    word_count = len(words)

    if word_count == 0:
        return jsonify({'message': 'Message cannot be empty'}), 400

    if word_count > 50:
        return jsonify({
            'message': f'Message exceeds word limit! Max 50 words allowed per message. (Current: {word_count} words)'
        }), 400

    created_at = datetime.datetime.now().isoformat()
    msg_id = None

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute('''
            INSERT INTO Messages (senderid, receiverid, senderrole, taskid, messagetext, wordcount, createdat)
            VALUES (%s, %s, %s, %s, %s, %s, NOW())
            RETURNING messageid, createdat
        ''', (sender_id, receiver_id, sender_role, task_id, message_text, word_count))
        new_row = cur.fetchone()
        conn.commit()
        cur.close()
        conn.close()

        if new_row:
            msg_id = new_row['messageid']
            created_at = format_date(new_row['createdat'])
    except Exception as e:
        print("DB Error send_chat_message:", e)
        msg_id = len(MESSAGES_FALLBACK) + 1

    msg_obj = {
        'id': msg_id,
        'senderId': sender_id,
        'receiverId': receiver_id,
        'senderRole': sender_role,
        'taskId': task_id,
        'messageText': message_text,
        'wordCount': word_count,
        'createdAt': created_at
    }
    MESSAGES_FALLBACK.append(msg_obj)

    return jsonify({
        'success': True,
        'message': 'Message sent successfully',
        'chatMessage': msg_obj
    }), 201


# ---------------------------------------------------------
# Student Reports & AI Report Writer
# ---------------------------------------------------------

def _serialize_report(row, task_title=None):
    return {
        'reportId': row['reportid'],
        'studentId': row['studentid'],
        'taskId': row['taskid'],
        'title': row['title'],
        'content': row['content'],
        'taskTitle': task_title if task_title is not None else row.get('tasktitle'),
        'createdAt': format_date(row.get('createdat')),
        'updatedAt': format_date(row.get('updatedat')),
    }


def _parse_optional_task_id(raw_value):
    if raw_value is None or raw_value == '':
        return None, None
    if isinstance(raw_value, bool):
        return None, 'taskId must be a valid integer'
    try:
        task_id = int(raw_value)
    except (TypeError, ValueError):
        return None, 'taskId must be a valid integer'
    if task_id <= 0:
        return None, 'taskId must be a positive integer'
    return task_id, None


def _is_student_owner(auth_user, student_id):
    return (
        auth_user
        and auth_user.get('role') == 'student'
        and str(auth_user.get('uid') or '').strip().upper() == str(student_id or '').strip().upper()
    )


def _fetch_task_by_id(cur, task_id):
    cur.execute(
        '''
        SELECT taskid, title, description, creditcoins, deadline, status, department, category
        FROM Task
        WHERE taskid = %s
        ''',
        (task_id,)
    )
    return cur.fetchone()


def _call_gemini_report_writer(instructions, title=None, task_row=None):
    if genai is None or genai_types is None or genai_errors is None:
        return None, (
            'Google Gemini SDK (google-genai) is not installed on the server. Install backend/requirements.txt and restart Flask.',
            503
        )

    api_key = _clean_env('GEMINI_API_KEY')
    if not api_key or api_key.startswith('your_'):
        return None, (
            'AI Report Writer is not configured. Set GEMINI_API_KEY in backend/.env on the server to enable report generation.',
            503
        )

    model = _clean_env('GEMINI_MODEL', 'gemini-2.5-flash') or 'gemini-2.5-flash'

    system_prompt = (
        "You are an academic and campus-activity report writing assistant for CredImpact students. "
        "Write a clear, well-structured, professional report in plain text using the student's notes "
        "and optional task context. Organize the report with concise section headings (for example: "
        "Overview, Key Contributions, Outcomes, and Reflection/Next Steps) only where supported by the input. "
        "Do not invent metrics, dates, names, or accomplishments that are not provided in the notes or task context."
    )

    user_parts = []
    if title:
        user_parts.append(f"Report Title: {title}")
    if task_row:
        task_lines = [f"Task Title: {task_row.get('title') or ''}"]
        if task_row.get('description'):
            task_lines.append(f"Task Description: {task_row['description']}")
        if task_row.get('department'):
            task_lines.append(f"Department: {task_row['department']}")
        if task_row.get('category'):
            task_lines.append(f"Category: {task_row['category']}")
        if task_row.get('creditcoins') is not None:
            task_lines.append(f"Credit Coins: {task_row['creditcoins']} CC")
        if task_row.get('deadline'):
            task_lines.append(f"Deadline: {format_date(task_row['deadline'])}")
        if task_row.get('status'):
            task_lines.append(f"Task Status: {task_row['status']}")
        user_parts.append("Related Task Context:\n" + "\n".join(task_lines))

    user_parts.append(f"Student Notes / Bullet Points / Instructions:\n{instructions}")
    user_parts.append(
        "Generate a polished draft report ready for the student to review, edit, and save. "
        "Avoid Markdown bold/heading symbols like ### or ** so it reads cleanly inside a plain textarea."
    )

    try:
        client = genai.Client(api_key=api_key)
        response = client.models.generate_content(
            model=model,
            contents="\n\n".join(user_parts),
            config=genai_types.GenerateContentConfig(
                system_instruction=system_prompt,
                temperature=0.4,
                max_output_tokens=2048,
            ),
        )
    except genai_errors.APIError as e:
        code = getattr(e, 'code', None)
        status_text = str(getattr(e, 'status', '') or '').upper()
        api_message = str(getattr(e, 'message', '') or '')
        print("Gemini API Error:", code, status_text)

        if code == 429 or 'RESOURCE_EXHAUSTED' in status_text:
            return None, ('Gemini API rate limit or quota exceeded. Please try again shortly.', 429)
        if code in (401, 403) or status_text in ('UNAUTHENTICATED', 'PERMISSION_DENIED'):
            return None, (
                'Gemini API key was rejected or lacks permission. Please verify GEMINI_API_KEY on the server.',
                401 if code == 401 else 403
            )
        if code == 404 or 'NOT_FOUND' in status_text:
            return None, (
                f'Gemini model "{model}" was not found. Please verify GEMINI_MODEL on the server.',
                502
            )
        if code == 400 and 'api key' in api_message.lower():
            return None, (
                'Gemini API key is invalid. Please verify GEMINI_API_KEY on the server.',
                401
            )
        return None, ('Gemini API request failed. Please try again later.', 502)
    except Exception as e:
        print("Gemini Request Exception:", type(e).__name__)
        return None, ('Failed to reach Google Gemini service. Please try again later.', 502)

    try:
        draft = (getattr(response, 'text', None) or '').strip()
    except Exception:
        draft = ''

    if not draft:
        return None, (
            'Gemini returned an empty response (it may have been filtered or truncated). Please rephrase your notes and try again.',
            502
        )

    return {'content': draft, 'draft': draft, 'model': model}, None


@app.route('/api/reports/student/<student_id>', methods=['GET'])
@require_auth
def get_student_reports(auth_user, student_id):
    if auth_user.get('role') != 'student':
        return jsonify({'message': 'Only students can access their reports'}), 403
    if not _is_student_owner(auth_user, student_id):
        return jsonify({'message': 'You are not authorized to view another student\'s reports'}), 403

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            '''
            SELECT r.reportid, r.studentid, r.taskid, r.title, r.content,
                   r.createdat, r.updatedat, t.title AS tasktitle
            FROM Reports r
            LEFT JOIN Task t ON r.taskid = t.taskid
            WHERE UPPER(r.studentid) = UPPER(%s)
            ORDER BY r.updatedat DESC, r.reportid DESC
            ''',
            (student_id,)
        )
        rows = cur.fetchall()
        cur.close()
        conn.close()
        return jsonify([_serialize_report(r) for r in rows]), 200
    except Exception as e:
        print("DB Error get_student_reports:", type(e).__name__, e)
        return jsonify({'message': 'Failed to load reports'}), 500


@app.route('/api/reports/<int:report_id>', methods=['GET'])
@require_auth
def get_single_report(auth_user, report_id):
    if auth_user.get('role') != 'student':
        return jsonify({'message': 'Only students can access their reports'}), 403

    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)
        cur.execute(
            '''
            SELECT r.reportid, r.studentid, r.taskid, r.title, r.content,
                   r.createdat, r.updatedat, t.title AS tasktitle
            FROM Reports r
            LEFT JOIN Task t ON r.taskid = t.taskid
            WHERE r.reportid = %s
            ''',
            (report_id,)
        )
        row = cur.fetchone()
        cur.close()
        conn.close()

        if not row:
            return jsonify({'message': 'Report not found'}), 404
        if not _is_student_owner(auth_user, row['studentid']):
            return jsonify({'message': 'You are not authorized to view this report'}), 403

        return jsonify(_serialize_report(row)), 200
    except Exception as e:
        print("DB Error get_single_report:", type(e).__name__, e)
        return jsonify({'message': 'Failed to load report'}), 500


@app.route('/api/reports', methods=['POST'])
@require_auth
def create_report(auth_user):
    if auth_user.get('role') != 'student':
        return jsonify({'message': 'Only students can create reports'}), 403

    data = request.json or {}
    title = str(data.get('title') or '').strip()
    content = str(data.get('content') or '').strip()
    task_id, task_err = _parse_optional_task_id(data.get('taskId'))

    if task_err:
        return jsonify({'message': task_err}), 400
    if not title:
        return jsonify({'message': 'Report title is required'}), 400
    if len(title) > 255:
        return jsonify({'message': 'Report title must be 255 characters or fewer'}), 400
    if not content:
        return jsonify({'message': 'Report content is required'}), 400

    auth_uid = str(auth_user.get('uid') or '').strip()
    if not auth_uid:
        return jsonify({'message': 'Authenticated student ID is missing'}), 401

    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute('SELECT studentid FROM Student WHERE UPPER(studentid) = UPPER(%s)', (auth_uid,))
        student_row = cur.fetchone()
        if not student_row:
            return jsonify({'message': 'Student account not found'}), 404

        canonical_student_id = student_row['studentid']
        task_title = None
        if task_id is not None:
            task_row = _fetch_task_by_id(cur, task_id)
            if not task_row:
                return jsonify({'message': 'Selected task not found'}), 404
            task_title = task_row['title']

        cur.execute(
            '''
            INSERT INTO Reports (studentid, taskid, title, content, createdat, updatedat)
            VALUES (%s, %s, %s, %s, NOW(), NOW())
            RETURNING reportid, studentid, taskid, title, content, createdat, updatedat
            ''',
            (canonical_student_id, task_id, title, content)
        )
        created = cur.fetchone()
        conn.commit()
        return jsonify(_serialize_report(created, task_title=task_title)), 201
    except Exception as e:
        if conn:
            conn.rollback()
        print("DB Error create_report:", type(e).__name__, e)
        return jsonify({'message': 'Failed to create report'}), 500
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()


@app.route('/api/reports/<int:report_id>', methods=['PUT'])
@require_auth
def update_report(auth_user, report_id):
    if auth_user.get('role') != 'student':
        return jsonify({'message': 'Only students can edit their reports'}), 403

    data = request.json or {}
    title = str(data.get('title') or '').strip()
    content = str(data.get('content') or '').strip()

    if not title:
        return jsonify({'message': 'Report title is required'}), 400
    if len(title) > 255:
        return jsonify({'message': 'Report title must be 255 characters or fewer'}), 400
    if not content:
        return jsonify({'message': 'Report content is required'}), 400

    has_task_id = 'taskId' in data
    task_id = None
    if has_task_id:
        task_id, task_err = _parse_optional_task_id(data.get('taskId'))
        if task_err:
            return jsonify({'message': task_err}), 400

    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute('SELECT reportid, studentid, taskid FROM Reports WHERE reportid = %s', (report_id,))
        existing = cur.fetchone()
        if not existing:
            return jsonify({'message': 'Report not found'}), 404
        if not _is_student_owner(auth_user, existing['studentid']):
            return jsonify({'message': 'You are not authorized to edit this report'}), 403

        next_task_id = task_id if has_task_id else existing['taskid']
        task_title = None
        if next_task_id is not None:
            task_row = _fetch_task_by_id(cur, next_task_id)
            if not task_row:
                return jsonify({'message': 'Selected task not found'}), 404
            task_title = task_row['title']

        cur.execute(
            '''
            UPDATE Reports
            SET title = %s, content = %s, taskid = %s, updatedat = NOW()
            WHERE reportid = %s
            RETURNING reportid, studentid, taskid, title, content, createdat, updatedat
            ''',
            (title, content, next_task_id, report_id)
        )
        updated = cur.fetchone()
        conn.commit()
        return jsonify(_serialize_report(updated, task_title=task_title)), 200
    except Exception as e:
        if conn:
            conn.rollback()
        print("DB Error update_report:", type(e).__name__, e)
        return jsonify({'message': 'Failed to update report'}), 500
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()


@app.route('/api/reports/<int:report_id>', methods=['DELETE'])
@require_auth
def delete_report(auth_user, report_id):
    if auth_user.get('role') != 'student':
        return jsonify({'message': 'Only students can delete their reports'}), 403

    conn = None
    cur = None
    try:
        conn = get_db_connection()
        cur = conn.cursor(cursor_factory=RealDictCursor)

        cur.execute('SELECT reportid, studentid FROM Reports WHERE reportid = %s', (report_id,))
        existing = cur.fetchone()
        if not existing:
            return jsonify({'message': 'Report not found'}), 404
        if not _is_student_owner(auth_user, existing['studentid']):
            return jsonify({'message': 'You are not authorized to delete this report'}), 403

        cur.execute('DELETE FROM Reports WHERE reportid = %s', (report_id,))
        conn.commit()
        return jsonify({
            'success': True,
            'message': 'Report deleted successfully',
            'reportId': report_id,
        }), 200
    except Exception as e:
        if conn:
            conn.rollback()
        print("DB Error delete_report:", type(e).__name__, e)
        return jsonify({'message': 'Failed to delete report'}), 500
    finally:
        if cur:
            cur.close()
        if conn:
            conn.close()


@app.route('/api/reports/generate', methods=['POST'])
@require_auth
def generate_report_draft(auth_user):
    if auth_user.get('role') != 'student':
        return jsonify({'message': 'Only students can generate report drafts'}), 403

    data = request.json or {}
    instructions = str(data.get('instructions') or '').strip()
    title = str(data.get('title') or '').strip() or None
    task_id, task_err = _parse_optional_task_id(data.get('taskId'))

    if task_err:
        return jsonify({'message': task_err}), 400
    if not instructions:
        return jsonify({'message': 'Please provide bullet points or instructions for the AI Report Writer'}), 400
    if len(instructions) > 4000:
        return jsonify({'message': 'Instructions must be 4000 characters or fewer'}), 400
    if title and len(title) > 255:
        return jsonify({'message': 'Report title must be 255 characters or fewer'}), 400

    task_row = None
    if task_id is not None:
        conn = None
        cur = None
        try:
            conn = get_db_connection()
            cur = conn.cursor(cursor_factory=RealDictCursor)
            task_row = _fetch_task_by_id(cur, task_id)
            if not task_row:
                return jsonify({'message': 'Selected task not found'}), 404
        except Exception as e:
            print("DB Error loading task context for AI report:", type(e).__name__, e)
            return jsonify({'message': 'Failed to load task context from database'}), 500
        finally:
            if cur:
                cur.close()
            if conn:
                conn.close()

    result, err = _call_gemini_report_writer(instructions=instructions, title=title, task_row=task_row)
    if err:
        message, status_code = err
        return jsonify({'message': message}), status_code

    return jsonify({
        **result,
        'taskContextUsed': bool(task_row),
    }), 200


if __name__ == '__main__':
    port = int(os.getenv('PORT', 5000))
    debug_mode = os.getenv('FLASK_DEBUG', 'false').lower() == 'true'
    app.run(host='0.0.0.0', port=port, debug=debug_mode)
