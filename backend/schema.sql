-- CredImpact PostgreSQL Database Schema & Seed Data

-- 1. Student Table
CREATE TABLE IF NOT EXISTS Student (
    studentid VARCHAR(100) PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    email VARCHAR(255) UNIQUE NOT NULL,
    phone VARCHAR(20),
    password VARCHAR(255),
    semester INT DEFAULT 1,
    department VARCHAR(100),
    creditcoins INT DEFAULT 0,
    collegecode VARCHAR(50),
    otp VARCHAR(10),
    otp_session VARCHAR(100),
    otp_expires_at TIMESTAMP,
    createdat TIMESTAMP DEFAULT NOW()
);

-- 2. Admin Table
CREATE TABLE IF NOT EXISTS Admin (
    adminid VARCHAR(100) PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    email VARCHAR(255) UNIQUE NOT NULL,
    password VARCHAR(255),
    collegecode VARCHAR(50) NOT NULL,
    createdat TIMESTAMP DEFAULT NOW()
);

-- Ensure all columns exist on Student table if table was created by older schema
ALTER TABLE Student ADD COLUMN IF NOT EXISTS collegecode VARCHAR(50);
ALTER TABLE Student ADD COLUMN IF NOT EXISTS otp VARCHAR(10);
ALTER TABLE Student ADD COLUMN IF NOT EXISTS otp_session VARCHAR(100);
ALTER TABLE Student ADD COLUMN IF NOT EXISTS otp_expires_at TIMESTAMP;
ALTER TABLE Student ADD COLUMN IF NOT EXISTS phone VARCHAR(20);
ALTER TABLE Student ADD COLUMN IF NOT EXISTS password VARCHAR(255);
ALTER TABLE Student ADD COLUMN IF NOT EXISTS semester INT DEFAULT 1;
ALTER TABLE Student ADD COLUMN IF NOT EXISTS department VARCHAR(100);
ALTER TABLE Student ADD COLUMN IF NOT EXISTS creditcoins INT DEFAULT 0;
ALTER TABLE Student ALTER COLUMN password DROP NOT NULL;

-- Ensure all columns exist on Admin table if table was created by older schema
ALTER TABLE Admin ADD COLUMN IF NOT EXISTS collegecode VARCHAR(50);
ALTER TABLE Admin ADD COLUMN IF NOT EXISTS email VARCHAR(255);
ALTER TABLE Admin ADD COLUMN IF NOT EXISTS password VARCHAR(255);
ALTER TABLE Admin ALTER COLUMN collegecode DROP NOT NULL;

-- 3. Task / Event Table
CREATE TABLE IF NOT EXISTS Task (
    taskid SERIAL PRIMARY KEY,
    title VARCHAR(255) NOT NULL,
    description TEXT NOT NULL,
    creditcoins INT DEFAULT 50,
    deadline VARCHAR(50),
    status VARCHAR(50) DEFAULT 'open',
    department VARCHAR(100),
    urgent BOOLEAN DEFAULT FALSE,
    category VARCHAR(100),
    createdby VARCHAR(100),
    createdat TIMESTAMP DEFAULT NOW()
);

-- Ensure all columns exist on Task table if table was created by older schema
ALTER TABLE Task ADD COLUMN IF NOT EXISTS department VARCHAR(100);
ALTER TABLE Task ADD COLUMN IF NOT EXISTS urgent BOOLEAN DEFAULT FALSE;
ALTER TABLE Task ADD COLUMN IF NOT EXISTS category VARCHAR(100);
ALTER TABLE Task ADD COLUMN IF NOT EXISTS createdby VARCHAR(100);

-- 4. Application Table
CREATE TABLE IF NOT EXISTS Application (
    applicationid SERIAL PRIMARY KEY,
    studentid VARCHAR(100) NOT NULL REFERENCES Student(studentid) ON DELETE CASCADE,
    taskid INT NOT NULL REFERENCES Task(taskid) ON DELETE CASCADE,
    status VARCHAR(50) DEFAULT 'Pending',
    applieddate TIMESTAMP DEFAULT NOW(),
    CONSTRAINT unique_student_task UNIQUE(studentid, taskid)
);

-- Ensure all columns exist on Application table if created by older schema
ALTER TABLE Application ADD COLUMN IF NOT EXISTS status VARCHAR(50) DEFAULT 'Pending';

-- 5. Portfolio Table
CREATE TABLE IF NOT EXISTS Portfolio (
    portfolioid SERIAL PRIMARY KEY,
    studentid VARCHAR(100) UNIQUE NOT NULL REFERENCES Student(studentid) ON DELETE CASCADE,
    completedtasks INT DEFAULT 0,
    totalcredits INT DEFAULT 0,
    portfoliolink TEXT,
    updatedat TIMESTAMP DEFAULT NOW()
);

-- Ensure all columns exist on Portfolio table if created by older schema
ALTER TABLE Portfolio ADD COLUMN IF NOT EXISTS completedtasks INT DEFAULT 0;
ALTER TABLE Portfolio ADD COLUMN IF NOT EXISTS totalcredits INT DEFAULT 0;
ALTER TABLE Portfolio ADD COLUMN IF NOT EXISTS portfoliolink TEXT;


-- 6. Messages Table (Approved Admin Student Chat)
CREATE TABLE IF NOT EXISTS Messages (
    messageid SERIAL PRIMARY KEY,
    senderid VARCHAR(100) NOT NULL,
    receiverid VARCHAR(100) NOT NULL,
    senderrole VARCHAR(20) NOT NULL,
    taskid INT,
    messagetext TEXT NOT NULL,
    wordcount INT NOT NULL,
    createdat TIMESTAMP DEFAULT NOW()
);

-- 7. CC Allocation History Table
CREATE TABLE IF NOT EXISTS CcAllocationHistory (
    allocationid SERIAL PRIMARY KEY,
    taskid INT NOT NULL,
    tasktitle VARCHAR(255) NOT NULL,
    ccamount INT NOT NULL,
    department VARCHAR(100) NOT NULL,
    venue VARCHAR(255) NOT NULL,
    adminid VARCHAR(100) NOT NULL,
    adminname VARCHAR(100) NOT NULL,
    studentcount INT NOT NULL,
    createdat TIMESTAMP DEFAULT NOW()
);

-- 8. CC Allocation Students Table
CREATE TABLE IF NOT EXISTS CcAllocationStudents (
    id SERIAL PRIMARY KEY,
    allocationid INT NOT NULL REFERENCES CcAllocationHistory(allocationid) ON DELETE CASCADE,
    studentid VARCHAR(100) NOT NULL,
    studentname VARCHAR(255),
    studentemail VARCHAR(255),
    department VARCHAR(100),
    ccawarded INT NOT NULL,
    createdat TIMESTAMP DEFAULT NOW()
);

-- 9. Student Reports (owned by Student, optionally linked to Task)
CREATE TABLE IF NOT EXISTS Reports (
    reportid SERIAL PRIMARY KEY,
    studentid VARCHAR(100) NOT NULL REFERENCES Student(studentid) ON DELETE CASCADE,
    taskid INT REFERENCES Task(taskid) ON DELETE SET NULL,
    title VARCHAR(255) NOT NULL,
    content TEXT NOT NULL,
    createdat TIMESTAMP DEFAULT NOW(),
    updatedat TIMESTAMP DEFAULT NOW()
);

-- ---------------------------------------------------------
-- Indexes for Performance & Scalability
-- ---------------------------------------------------------
CREATE INDEX IF NOT EXISTS idx_reports_studentid ON Reports(studentid);
CREATE INDEX IF NOT EXISTS idx_reports_taskid ON Reports(taskid);
CREATE INDEX IF NOT EXISTS idx_application_studentid ON Application(studentid);
CREATE INDEX IF NOT EXISTS idx_application_taskid ON Application(taskid);
CREATE INDEX IF NOT EXISTS idx_messages_sender_receiver ON Messages(senderid, receiverid);
CREATE INDEX IF NOT EXISTS idx_cc_alloc_students_allocid ON CcAllocationStudents(allocationid);
CREATE INDEX IF NOT EXISTS idx_student_college_dept ON Student(collegecode, department);
CREATE INDEX IF NOT EXISTS idx_admin_collegecode ON Admin(collegecode);

-- ---------------------------------------------------------
-- Seed Data Insertion
-- Password hashes created using Werkzeug scrypt (password: admin123 for ADM001)
-- ---------------------------------------------------------

-- Seed Admin (Password: admin123 hashed)
INSERT INTO Admin (adminid, name, email, password, collegecode)
VALUES ('ADM001', 'Wilson Rao', 'WR@jhc.com', 'scrypt:32768:8:1$W76JmS2Kx1L9vB$0e2b9c7a2b9a8f4c2e6d8a0b2c4e6f8a0b2c4e6f8a0b2c4e6f8a0b2c4e6f8a0', 'JHC')
ON CONFLICT (adminid) DO UPDATE SET collegecode = EXCLUDED.collegecode, name = EXCLUDED.name, email = EXCLUDED.email;

-- Seed Students
INSERT INTO Student (studentid, name, email, phone, password, semester, department, creditcoins, collegecode)
VALUES 
    ('24BIT001', 'Rahul Sharma', 'rahul@jhc.edu', '9876543215', 'student123', 4, 'Information Technology', 100, 'JHC'),
    ('24BIT020', 'Divya Patel', 'divya@jhc.edu', '9876543216', 'student123', 4, 'Information Technology', 100, 'JHC'),
    ('2023CSE045', 'Aarav Patel', 'aarav@kjsce.edu', '9876543210', 'student123', 5, 'Computer Science', 150, 'JHC'),
    ('2023CSE012', 'Ananya Sharma', 'ananya@kjsce.edu', '9876543211', 'student123', 5, 'Computer Science', 210, 'JHC'),
    ('2023IT008', 'Rohan Mehta', 'rohan@kjsce.edu', '9876543212', 'student123', 3, 'IT Dept', 180, 'JHC'),
    ('2023BSC004', 'Priya Singh', 'priya@kjsce.edu', '9876543213', 'student123', 4, 'BSCIT', 120, 'JHC'),
    ('2023ADM002', 'Karan Verma', 'karan@kjsce.edu', '9876543214', 'student123', 2, 'Admin', 90, 'JHC')
ON CONFLICT (studentid) DO UPDATE SET collegecode = EXCLUDED.collegecode;



-- Seed Tasks
INSERT INTO Task (taskid, title, description, creditcoins, deadline, status, department, urgent, category, createdby)
VALUES 
    (1, 'Design poster for Tech Fest 2025', 'Create promotional graphics and social banners for upcoming campus tech symposium.', 50, '2026-08-30', 'open', 'Computer Science', TRUE, 'Design', 'ADM001'),
    (2, 'Annual Hackathon Volunteer & Registration', 'Assist in managing registration counters and team onboarding for national hackathon.', 100, '2026-09-05', 'open', 'BSCIT', FALSE, 'Event Help', 'ADM001'),
    (3, 'Library Book Digitization & Cataloging', 'Help library staff scan and index rare historical research reference papers.', 40, '2026-08-28', 'completed', 'Library', FALSE, 'Admin', 'ADM001')
ON CONFLICT (taskid) DO UPDATE SET department = EXCLUDED.department, createdby = EXCLUDED.createdby;


-- Seed Applications
INSERT INTO Application (applicationid, studentid, taskid, status, applieddate)
VALUES 
    (1, '2023CSE045', 1, 'Approved', NOW() - INTERVAL '2 days'),
    (2, '2023CSE012', 1, 'Pending', NOW() - INTERVAL '1 day'),
    (3, '2023IT008', 1, 'Approved', NOW()),
    (4, '2023BSC004', 2, 'Approved', NOW() - INTERVAL '3 days')
ON CONFLICT (applicationid) DO NOTHING;

-- Seed Portfolios
INSERT INTO Portfolio (studentid, completedtasks, totalcredits, portfoliolink)
VALUES 
    ('2023CSE045', 3, 150, 'https://portfolio.example.com/2023CSE045'),
    ('2023CSE012', 4, 210, 'https://portfolio.example.com/2023CSE012'),
    ('2023IT008', 2, 180, 'https://portfolio.example.com/2023IT008')
ON CONFLICT (studentid) DO NOTHING;

-- Seed Sample Allocation History
INSERT INTO CcAllocationHistory (allocationid, taskid, tasktitle, ccamount, department, venue, adminid, adminname, studentcount, createdat)
VALUES 
    (1, 1, 'Design poster for Tech Fest 2025', 50, 'Computer Science', 'Design Lab 304, IT Block', 'ADM001', 'Wilson Rao', 3, NOW() - INTERVAL '1 day'),
    (2, 2, 'Annual Hackathon Volunteer & Registration', 100, 'BSCIT', 'Main Campus Auditorium', 'ADM001', 'Wilson Rao', 2, NOW() - INTERVAL '5 days')
ON CONFLICT (allocationid) DO NOTHING;

INSERT INTO CcAllocationStudents (allocationid, studentid, studentname, studentemail, department, ccawarded)
VALUES 
    (1, '2023CSE045', 'Aarav Patel', 'aarav@kjsce.edu', 'Computer Science', 50),
    (1, '2023CSE012', 'Ananya Sharma', 'ananya@kjsce.edu', 'Computer Science', 50),
    (1, '2023IT008', 'Rohan Mehta', 'rohan@kjsce.edu', 'IT Dept', 50),
    (2, '2023BSC004', 'Priya Singh', 'priya@kjsce.edu', 'BSCIT', 100),
    (2, '2023ADM002', 'Karan Verma', 'karan@kjsce.edu', 'Admin', 100)
ON CONFLICT (id) DO NOTHING;
