import html
import os

try:
    import resend
except ImportError:
    resend = None

DEFAULT_FROM_EMAIL = 'CredImpact <onboarding@resend.dev>'


def _clean_env(key, default=''):
    val = os.getenv(key, default)
    if val is None:
        return default
    return str(val).strip().strip('"').strip("'")


def send_email(to_email, subject, html_body, text_body=None):
    """
    Send a single email via Resend. Never raises and never logs secrets.
    Returns a status dict: {'sent': bool, 'reason'?: str, 'id'?: str}.
    """
    if resend is None:
        print("Email skipped: resend SDK is not installed")
        return {'sent': False, 'reason': 'sdk_missing'}

    api_key = _clean_env('RESEND_API_KEY')
    if not api_key or api_key.startswith('your_'):
        print("Email skipped: RESEND_API_KEY is not configured")
        return {'sent': False, 'reason': 'not_configured'}

    recipient = (to_email or '').strip()
    if not recipient:
        print("Email skipped: recipient email is missing")
        return {'sent': False, 'reason': 'missing_recipient'}

    from_email = _clean_env('RESEND_FROM_EMAIL', DEFAULT_FROM_EMAIL) or DEFAULT_FROM_EMAIL

    params = {
        'from': from_email,
        'to': [recipient],
        'subject': subject,
        'html': html_body,
    }
    if text_body:
        params['text'] = text_body

    try:
        resend.api_key = api_key
        response = resend.Emails.send(params)
        email_id = response.get('id') if isinstance(response, dict) else getattr(response, 'id', None)
        return {'sent': True, 'id': email_id}
    except Exception as e:
        print("Resend email delivery failed:", type(e).__name__, str(e)[:200])
        return {'sent': False, 'reason': 'send_failed'}


def send_task_applied_notification(
    admin_email,
    admin_name=None,
    student_id=None,
    student_name=None,
    student_email=None,
    student_department=None,
    task_id=None,
    task_title=None,
    task_creditcoins=None,
    task_deadline=None,
    application_id=None,
    application_status='Pending',
    applied_date=None,
):
    """
    Send a Task Applied Notification email to the relevant admin (or
    RESEND_TEST_TO_EMAIL when testing on Resend's sandbox sender).
    """
    test_override = _clean_env('RESEND_TEST_TO_EMAIL')
    recipient = test_override or (admin_email or '').strip()

    safe_task_title = task_title or f'Task #{task_id}'
    safe_student_name = student_name or student_id or 'A student'
    subject = f'New Task Application: {safe_student_name} applied for {safe_task_title}'

    details = [
        ('Application ID', f'#{application_id}' if application_id is not None else 'N/A'),
        ('Status', application_status or 'Pending'),
        ('Applied On', applied_date or 'N/A'),
        ('Task', f'{safe_task_title} (ID: {task_id})' if task_id is not None else safe_task_title),
    ]
    if task_creditcoins is not None:
        details.append(('Credit Coins', f'{task_creditcoins} CC'))
    if task_deadline:
        details.append(('Task Deadline', str(task_deadline)))

    details.extend([
        ('Student Name', safe_student_name),
        ('Student ID', student_id or 'N/A'),
    ])
    if student_email:
        details.append(('Student Email', student_email))
    if student_department:
        details.append(('Department', student_department))

    text_lines = [
        f'Hello {admin_name or "Admin"},',
        '',
        f'{safe_student_name} has submitted an application for "{safe_task_title}".',
        '',
        'Application Details:',
    ]
    for label, value in details:
        text_lines.append(f'- {label}: {value}')
    if test_override and admin_email and test_override.lower() != admin_email.strip().lower():
        text_lines.extend(['', f'(Test mode routing: intended admin email is {admin_email})'])
    text_lines.extend(['', 'Review this application in the CredImpact Admin Dashboard.'])
    text_body = '\n'.join(text_lines)

    rows_html = ''.join(
        f'<tr>'
        f'<td style="padding:6px 12px 6px 0;color:#555;font-weight:600;vertical-align:top;">{html.escape(str(label))}</td>'
        f'<td style="padding:6px 0;color:#111;">{html.escape(str(value))}</td>'
        f'</tr>'
        for label, value in details
    )
    test_note_html = ''
    if test_override and admin_email and test_override.lower() != admin_email.strip().lower():
        test_note_html = (
            f'<p style="margin:12px 0 0;font-size:12px;color:#666;">'
            f'Test mode routing: intended admin email is {html.escape(admin_email)}.</p>'
        )

    html_body = (
        f'<div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;color:#111;line-height:1.5;">'
        f'<h2 style="margin:0 0 12px;font-size:18px;">New Task Application</h2>'
        f'<p style="margin:0 0 12px;">Hello {html.escape(admin_name or "Admin")},</p>'
        f'<p style="margin:0 0 16px;"><strong>{html.escape(safe_student_name)}</strong> '
        f'has applied for <strong>{html.escape(safe_task_title)}</strong>.</p>'
        f'<table style="border-collapse:collapse;font-size:14px;width:100%;">{rows_html}</table>'
        f'{test_note_html}'
        f'<p style="margin:18px 0 0;font-size:13px;color:#555;">'
        f'Log in to the CredImpact Admin Dashboard to review and take action.</p>'
        f'</div>'
    )

    return send_email(
        to_email=recipient,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
    )


def send_task_approved_notification(
    student_email,
    student_name=None,
    student_id=None,
    task_id=None,
    task_title=None,
    task_description=None,
    task_creditcoins=None,
    task_deadline=None,
    task_department=None,
    task_category=None,
    application_id=None,
    applied_date=None,
    approved_by=None,
):
    """
    Send a Task Approved Notification email to the student (or
    RESEND_TEST_TO_EMAIL when testing on Resend's sandbox sender).
    """
    test_override = _clean_env('RESEND_TEST_TO_EMAIL')
    recipient = test_override or (student_email or '').strip()

    safe_task_title = task_title or f'Task #{task_id}'
    safe_student_name = student_name or student_id or 'Student'
    subject = f'Task Approved: {safe_task_title}'

    details = [
        ('Application ID', f'#{application_id}' if application_id is not None else 'N/A'),
        ('Status', 'Approved'),
        ('Task', f'{safe_task_title} (ID: {task_id})' if task_id is not None else safe_task_title),
    ]
    if task_description:
        details.append(('Task Description', task_description))
    if task_department:
        details.append(('Department', task_department))
    if task_category:
        details.append(('Category', task_category))
    if task_creditcoins is not None:
        details.append(('Credit Coins', f'{task_creditcoins} CC'))
    if task_deadline:
        details.append(('Task Deadline', str(task_deadline)))
    if applied_date:
        details.append(('Applied On', applied_date))
    if approved_by:
        details.append(('Approved By', approved_by))

    text_lines = [
        f'Hello {safe_student_name},',
        '',
        f'Good news! Your application for "{safe_task_title}" has been approved.',
        '',
        'Task & Application Details:',
    ]
    for label, value in details:
        text_lines.append(f'- {label}: {value}')
    if test_override and student_email and test_override.lower() != student_email.strip().lower():
        text_lines.extend(['', f'(Test mode routing: intended student email is {student_email})'])
    text_lines.extend(['', 'Log in to CredImpact to view the task and chat with your admin.'])
    text_body = '\n'.join(text_lines)

    rows_html = ''.join(
        f'<tr>'
        f'<td style="padding:6px 12px 6px 0;color:#555;font-weight:600;vertical-align:top;white-space:nowrap;">{html.escape(str(label))}</td>'
        f'<td style="padding:6px 0;color:#111;">{html.escape(str(value))}</td>'
        f'</tr>'
        for label, value in details
    )
    test_note_html = ''
    if test_override and student_email and test_override.lower() != student_email.strip().lower():
        test_note_html = (
            f'<p style="margin:12px 0 0;font-size:12px;color:#666;">'
            f'Test mode routing: intended student email is {html.escape(student_email)}.</p>'
        )

    html_body = (
        f'<div style="font-family:Arial,sans-serif;max-width:560px;margin:0 auto;color:#111;line-height:1.5;">'
        f'<h2 style="margin:0 0 12px;font-size:18px;">Task Application Approved</h2>'
        f'<p style="margin:0 0 12px;">Hello {html.escape(safe_student_name)},</p>'
        f'<p style="margin:0 0 16px;">Your application for <strong>{html.escape(safe_task_title)}</strong> '
        f'has been <strong>approved</strong>.</p>'
        f'<table style="border-collapse:collapse;font-size:14px;width:100%;">{rows_html}</table>'
        f'{test_note_html}'
        f'<p style="margin:18px 0 0;font-size:13px;color:#555;">'
        f'Log in to CredImpact to view your approved task details and coordinate with your admin.</p>'
        f'</div>'
    )

    return send_email(
        to_email=recipient,
        subject=subject,
        html_body=html_body,
        text_body=text_body,
    )
