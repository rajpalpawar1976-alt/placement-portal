# app.py - Main Flask application file

import os
import sqlite3
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, flash, session, send_from_directory
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = 'super_secret_key'  # Change this in production

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'placement_portal.db')
UPLOAD_ROOT = os.path.join(BASE_DIR, 'uploads')
RESUME_SUBDIR = 'resumes'
ALLOWED_RESUME_EXTENSIONS = {'pdf', 'doc', 'docx'}
app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024

_db_initialized = False

# Database connection function
def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def ensure_student_profile(conn, user_id):
    profile = conn.execute('SELECT * FROM student_profiles WHERE user_id = ?', (user_id,)).fetchone()
    if profile:
        return profile
    user = conn.execute('SELECT username, email FROM users WHERE id = ?', (user_id,)).fetchone()
    name = ''
    if user:
        name = user['username'] or user['email'] or ''
    conn.execute('INSERT OR IGNORE INTO student_profiles (user_id, name) VALUES (?, ?)', (user_id, name))
    conn.commit()
    return conn.execute('SELECT * FROM student_profiles WHERE user_id = ?', (user_id,)).fetchone()

def allowed_resume_file(filename):
    if not filename or '.' not in filename:
        return False
    ext = filename.rsplit('.', 1)[1].lower()
    return ext in ALLOWED_RESUME_EXTENSIONS

# Initialize database programmatically
def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    
    # Create users table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            role TEXT NOT NULL,  -- admin, company, student
            approved INTEGER DEFAULT 0,  -- 0: pending, 1: approved (for companies)
            blacklisted INTEGER DEFAULT 0
        )
    ''')
    
    # Create company_profiles table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS company_profiles (
            user_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            hr_contact TEXT,
            website TEXT,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')
    
    # Create student_profiles table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS student_profiles (
            user_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            contact TEXT,
            department TEXT,
            year TEXT,
            cgpa REAL,
            skills TEXT,
            resume TEXT,  -- Could store file path or URL
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    ''')
    
    # Create placement_drives table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS placement_drives (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            description TEXT,
            eligibility TEXT,
            deadline DATE NOT NULL,
            status TEXT DEFAULT 'pending',  -- pending, approved, closed
            location TEXT,
            salary TEXT,
            openings INTEGER,
            FOREIGN KEY (company_id) REFERENCES users (id)
        )
    ''')
    
    # Create applications table
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            drive_id INTEGER NOT NULL,
            application_date DATE NOT NULL,
            status TEXT DEFAULT 'applied',  -- applied, shortlisted, selected, rejected
            UNIQUE (student_id, drive_id),
            FOREIGN KEY (student_id) REFERENCES users (id),
            FOREIGN KEY (drive_id) REFERENCES placement_drives (id)
        )
    ''')

    def ensure_column(table_name, column_name, column_def):
        existing = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        existing_names = {row[1] for row in existing}
        if column_name not in existing_names:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_def}")

    ensure_column('student_profiles', 'resume', 'resume TEXT')
    ensure_column('student_profiles', 'department', 'department TEXT')
    ensure_column('student_profiles', 'year', 'year TEXT')
    ensure_column('student_profiles', 'cgpa', 'cgpa REAL')
    ensure_column('student_profiles', 'skills', 'skills TEXT')

    ensure_column('users', 'username', 'username TEXT')
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username ON users(username)')
    conn.execute('UPDATE users SET username = email WHERE username IS NULL')

    # Create admin if not exists
    cursor.execute("SELECT * FROM users WHERE role = 'admin'")
    if not cursor.fetchone():
        admin_password = generate_password_hash('admin123')  # Default password, change it
        cursor.execute(
            "INSERT INTO users (username, email, password, role, approved) VALUES (?, ?, ?, 'admin', 1)",
            ('admin', 'admin@example.com', admin_password),
        )

    ensure_column('placement_drives', 'location', 'location TEXT')
    ensure_column('placement_drives', 'salary', 'salary TEXT')
    ensure_column('placement_drives', 'openings', 'openings INTEGER')

    conn.commit()
    conn.close()

init_db()  # Initialize DB on app start


@app.before_request
def _ensure_db_initialized():
    global _db_initialized
    if not _db_initialized:
        init_db()
        _db_initialized = True

# Helper to check if user is logged in and has role
def is_logged_in(role=None):
    user_id = session.get('user_id')
    if not user_id:
        return False
    if role and session.get('role') != role:
        return False

    try:
        conn = get_db_connection()
        user = conn.execute(
            'SELECT id, role, approved, blacklisted FROM users WHERE id = ?',
            (user_id,),
        ).fetchone()
        conn.close()
    except sqlite3.OperationalError:
        init_db()
        session.clear()
        return False

    if not user:
        session.clear()
        return False
    if user['role'] != session.get('role'):
        session.clear()
        return False
    if user['blacklisted'] == 1:
        session.clear()
        flash('Your account is blacklisted.', 'danger')
        return False
    if user['role'] == 'company' and user['approved'] == 0:
        session.clear()
        flash('Your account is pending approval.', 'warning')
        return False
    return True

# Login route
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        identifier = request.form.get('email') or request.form.get('username')
        password = request.form['password']
        if not identifier:
            flash('Email is required.', 'danger')
            return redirect(url_for('login'))
        conn = get_db_connection()
        user = conn.execute(
            'SELECT * FROM users WHERE email = ? OR username = ?',
            (identifier, identifier),
        ).fetchone()
        conn.close()
        if user and check_password_hash(user['password'], password):
            if user['blacklisted'] == 1:
                flash('Your account is blacklisted.', 'danger')
                return redirect(url_for('login'))
            if user['role'] == 'company' and user['approved'] == 0:
                flash('Your account is pending approval.', 'warning')
                return redirect(url_for('login'))
            session['user_id'] = user['id']
            session['role'] = user['role']
            flash('Logged in successfully!', 'success')
            if user['role'] == 'admin':
                return redirect(url_for('admin_dashboard'))
            elif user['role'] == 'company':
                return redirect(url_for('company_dashboard'))
            else:
                return redirect(url_for('student_dashboard'))
        else:
            flash('Invalid credentials.', 'danger')

    return render_template('login.html')


@app.route('/student/drive/<int:drive_id>')
def student_drive_details(drive_id):
    if not is_logged_in('student'):
        return redirect(url_for('login'))
    user_id = session['user_id']
    today = datetime.now().date().isoformat()
    conn = get_db_connection()
    drive = conn.execute('''
        SELECT pd.*, cp.name AS company_name, cp.hr_contact, cp.website
        FROM placement_drives pd
        JOIN company_profiles cp ON pd.company_id = cp.user_id
        WHERE pd.id = ? AND pd.status = 'approved'
    ''', (drive_id,)).fetchone()
    if not drive:
        conn.close()
        flash('Drive not found.', 'danger')
        return redirect(url_for('student_dashboard'))
    already_applied = conn.execute(
        'SELECT 1 FROM applications WHERE student_id = ? AND drive_id = ?',
        (user_id, drive_id),
    ).fetchone()
    can_apply = (drive['deadline'] >= today) and (not already_applied)
    conn.close()
    return render_template(
        'student_drive_details.html',
        drive=drive,
        already_applied=bool(already_applied),
        can_apply=can_apply,
    )


@app.route('/student/history')
def student_history():
    if not is_logged_in('student'):
        return redirect(url_for('login'))
    user_id = session['user_id']
    conn = get_db_connection()
    history = conn.execute('''
        SELECT a.id,
               a.application_date,
               a.status,
               pd.id AS drive_id,
               pd.title AS drive_title,
               cp.name AS company_name
        FROM applications a
        JOIN placement_drives pd ON a.drive_id = pd.id
        JOIN company_profiles cp ON pd.company_id = cp.user_id
        WHERE a.student_id = ?
        ORDER BY a.application_date DESC, a.id DESC
    ''', (user_id,)).fetchall()
    conn.close()
    return render_template('student_history.html', history=history)


@app.route('/admin/student/edit/<int:id>', methods=['GET', 'POST'])
def admin_edit_student(id):
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    student = conn.execute('''
        SELECT u.id, u.email, u.blacklisted, sp.name, sp.contact
        FROM users u
        JOIN student_profiles sp ON u.id = sp.user_id
        WHERE u.role = 'student' AND u.id = ?
    ''', (id,)).fetchone()
    if not student:
        conn.close()
        flash('Student not found.', 'danger')
        return redirect(url_for('admin_students'))
    if request.method == 'POST':
        email = request.form['email']
        name = request.form['name']
        contact = request.form['contact']
        try:
            conn.execute('UPDATE users SET email = ? WHERE id = ? AND role = \'student\'', (email, id))
            conn.execute('UPDATE student_profiles SET name = ?, contact = ? WHERE user_id = ?', (name, contact, id))
            conn.commit()
        except sqlite3.IntegrityError:
            flash('Email already registered.', 'danger')
            conn.close()
            return render_template('admin_edit_student.html', student=student)
        conn.close()
        flash('Student updated.', 'success')
        return redirect(url_for('admin_students'))
    conn.close()
    return render_template('admin_edit_student.html', student=student)


@app.route('/admin/company/edit/<int:id>', methods=['GET', 'POST'])
def admin_edit_company(id):
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    company = conn.execute('''
        SELECT u.id, u.email, u.approved, u.blacklisted, cp.name, cp.hr_contact, cp.website
        FROM users u
        JOIN company_profiles cp ON u.id = cp.user_id
        WHERE u.role = 'company' AND u.id = ?
    ''', (id,)).fetchone()
    if not company:
        conn.close()
        flash('Company not found.', 'danger')
        return redirect(url_for('admin_companies'))
    if request.method == 'POST':
        email = request.form['email']
        name = request.form['name']
        hr_contact = request.form['hr_contact']
        website = request.form['website']
        try:
            conn.execute('UPDATE users SET email = ? WHERE id = ? AND role = \'company\'', (email, id))
            conn.execute(
                'UPDATE company_profiles SET name = ?, hr_contact = ?, website = ? WHERE user_id = ?',
                (name, hr_contact, website, id),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            flash('Email already registered.', 'danger')
            conn.close()
            return render_template('admin_edit_company.html', company=company)
        conn.close()
        flash('Company updated.', 'success')
        return redirect(url_for('admin_companies'))
    conn.close()
    return render_template('admin_edit_company.html', company=company)

# Logout route
@app.route('/logout')
def logout():
    session.clear()
    flash('Logged out successfully.', 'success')
    return redirect(url_for('login'))

# Company registration
@app.route('/company/register', methods=['GET', 'POST'])
def company_register():
    if request.method == 'POST':
        email = request.form['email']
        username = email
        password = generate_password_hash(request.form['password'])
        name = request.form['name']
        hr_contact = request.form['hr_contact']
        website = request.form['website']
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO users (username, email, password, role, approved) VALUES (?, ?, ?, 'company', 0)",
                (username, email, password),
            )
            user_id = cursor.lastrowid
            cursor.execute("INSERT INTO company_profiles (user_id, name, hr_contact, website) VALUES (?, ?, ?, ?)", 
                           (user_id, name, hr_contact, website))
            conn.commit()
            flash('Registration submitted. Await admin approval.', 'success')
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('Email or username already registered.', 'danger')
        finally:
            conn.close()
    return render_template('company_register.html')

# Student registration
@app.route('/student/register', methods=['GET', 'POST'])
def student_register():
    if request.method == 'POST':
        email = request.form['email']
        username = email
        password = generate_password_hash(request.form['password'])
        name = request.form['name']
        contact = request.form['contact']
        department = request.form.get('department')
        year = request.form.get('year')
        cgpa = request.form.get('cgpa')
        cgpa = float(cgpa) if cgpa else None
        skills = request.form.get('skills')
        # resume = request.form['resume']  # Handle file upload if needed, skipped for simplicity
        conn = get_db_connection()
        try:
            cursor = conn.cursor()
            cursor.execute(
                "INSERT INTO users (username, email, password, role, approved) VALUES (?, ?, ?, 'student', 1)",
                (username, email, password),
            )
            user_id = cursor.lastrowid
            cursor.execute(
                "INSERT INTO student_profiles (user_id, name, contact, department, year, cgpa, skills) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, name, contact, department, year, cgpa, skills),
            )
            conn.commit()
            flash('Registration successful. You can now log in.', 'success')
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash('Email or username already registered.', 'danger')
        finally:
            conn.close()
    return render_template('student_register.html')

# Admin dashboard
@app.route('/admin/dashboard')
def admin_dashboard():
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    total_students = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'student'").fetchone()[0]
    total_companies = conn.execute("SELECT COUNT(*) FROM users WHERE role = 'company'").fetchone()[0]
    total_drives = conn.execute("SELECT COUNT(*) FROM placement_drives").fetchone()[0]
    total_applications = conn.execute("SELECT COUNT(*) FROM applications").fetchone()[0]
    pending_companies = conn.execute('''
        SELECT u.id, u.email, cp.name
        FROM users u
        JOIN company_profiles cp ON u.id = cp.user_id
        WHERE u.role = 'company' AND u.approved = 0 AND u.blacklisted = 0
        ORDER BY u.id DESC
        LIMIT 5
    ''').fetchall()
    pending_drives = conn.execute('''
        SELECT pd.id, pd.title, cp.name AS company_name
        FROM placement_drives pd
        JOIN company_profiles cp ON pd.company_id = cp.user_id
        WHERE pd.status = 'pending'
        ORDER BY pd.id DESC
        LIMIT 5
    ''').fetchall()
    conn.close()
    return render_template(
        'admin_dashboard.html',
        total_students=total_students,
        total_companies=total_companies,
        total_drives=total_drives,
        total_applications=total_applications,
        pending_companies=pending_companies,
        pending_drives=pending_drives,
    )

# Admin approve/reject companies
@app.route('/admin/companies')
def admin_companies():
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    companies = conn.execute('''
        SELECT u.id, u.email, u.approved, u.blacklisted, cp.name, cp.hr_contact, cp.website 
        FROM users u JOIN company_profiles cp ON u.id = cp.user_id WHERE u.role = 'company'
    ''').fetchall()
    conn.close()
    return render_template('admin_companies.html', companies=companies)

@app.route('/admin/company/approve/<int:id>')
def admin_approve_company(id):
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    conn.execute("UPDATE users SET approved = 1 WHERE id = ? AND role = 'company'", (id,))
    conn.commit()
    conn.close()
    flash('Company approved.', 'success')
    return redirect(url_for('admin_companies'))

@app.route('/admin/company/reject/<int:id>')
def admin_reject_company(id):
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    conn.execute("UPDATE users SET approved = 0 WHERE id = ? AND role = 'company'", (id,))
    conn.commit()
    conn.close()
    flash('Company rejected.', 'warning')
    return redirect(url_for('admin_companies'))

@app.route('/admin/company/blacklist/<int:id>')
def admin_blacklist_company(id):
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    conn.execute("UPDATE users SET blacklisted = 1 WHERE id = ? AND role = 'company'", (id,))
    conn.commit()
    conn.close()
    flash('Company blacklisted.', 'danger')
    return redirect(url_for('admin_companies'))

@app.route('/admin/company/delete/<int:id>')
def admin_delete_company(id):
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    drive_ids = conn.execute('SELECT id FROM placement_drives WHERE company_id = ?', (id,)).fetchall()
    drive_ids = [row['id'] for row in drive_ids]
    for drive_id in drive_ids:
        conn.execute('DELETE FROM applications WHERE drive_id = ?', (drive_id,))
    conn.execute('DELETE FROM placement_drives WHERE company_id = ?', (id,))
    conn.execute("DELETE FROM company_profiles WHERE user_id = ?", (id,))
    conn.execute("DELETE FROM users WHERE id = ? AND role = 'company'", (id,))
    conn.commit()
    conn.close()
    flash('Company deleted.', 'danger')
    return redirect(url_for('admin_companies'))

# Similar for students (edit, delete, blacklist)
@app.route('/admin/students')
def admin_students():
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    students = conn.execute('''
        SELECT u.id, u.email, u.blacklisted, sp.name, sp.contact, sp.resume
        FROM users u JOIN student_profiles sp ON u.id = sp.user_id WHERE u.role = 'student'
    ''').fetchall()
    conn.close()
    return render_template('admin_students.html', students=students)

@app.route('/admin/student/blacklist/<int:id>')
def admin_blacklist_student(id):
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    conn.execute("UPDATE users SET blacklisted = 1 WHERE id = ? AND role = 'student'", (id,))
    conn.commit()
    conn.close()
    flash('Student blacklisted.', 'danger')
    return redirect(url_for('admin_students'))

@app.route('/admin/student/delete/<int:id>')
def admin_delete_student(id):
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    conn.execute('DELETE FROM applications WHERE student_id = ?', (id,))
    conn.execute("DELETE FROM student_profiles WHERE user_id = ?", (id,))
    conn.execute("DELETE FROM users WHERE id = ? AND role = 'student'", (id,))
    conn.commit()
    conn.close()
    flash('Student deleted.', 'danger')
    return redirect(url_for('admin_students'))

# Admin manage drives
@app.route('/admin/drives')
def admin_drives():
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    drives = conn.execute('''
        SELECT pd.id, pd.title, pd.status, cp.name AS company_name
        FROM placement_drives pd JOIN company_profiles cp ON pd.company_id = cp.user_id
    ''').fetchall()
    conn.close()
    return render_template('admin_drives.html', drives=drives)

@app.route('/admin/drive/approve/<int:id>')
def admin_approve_drive(id):
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    conn.execute("UPDATE placement_drives SET status = 'approved' WHERE id = ?", (id,))
    conn.commit()
    conn.close()
    flash('Drive approved.', 'success')
    return redirect(url_for('admin_drives'))

@app.route('/admin/drive/reject/<int:id>')
def admin_reject_drive(id):
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    conn.execute("UPDATE placement_drives SET status = 'rejected' WHERE id = ?", (id,))
    conn.commit()
    conn.close()
    flash('Drive rejected.', 'warning')
    return redirect(url_for('admin_drives'))


@app.route('/admin/applications')
def admin_applications():
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    applications = conn.execute('''
        SELECT a.id,
               a.application_date,
               a.status,
               sp.name AS student_name,
               su.email AS student_email,
               pd.id AS drive_id,
               pd.title AS drive_title,
               cp.user_id AS company_id,
               cp.name AS company_name
        FROM applications a
        JOIN student_profiles sp ON a.student_id = sp.user_id
        JOIN users su ON a.student_id = su.id
        JOIN placement_drives pd ON a.drive_id = pd.id
        JOIN company_profiles cp ON pd.company_id = cp.user_id
        ORDER BY a.application_date DESC, a.id DESC
    ''').fetchall()
    conn.close()
    return render_template('admin_applications.html', applications=applications)

# Admin search
@app.route('/admin/search', methods=['GET', 'POST'])
def admin_search():
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    results = None
    if request.method == 'POST':
        query = request.form['query']
        search_type = request.form['type']  # 'student' or 'company'
        conn = get_db_connection()
        if search_type == 'student':
            results = conn.execute('''
                SELECT u.id, u.email, sp.name, sp.contact 
                FROM users u JOIN student_profiles sp ON u.id = sp.user_id 
                WHERE u.role = 'student' AND (sp.name LIKE ? OR u.email LIKE ? OR u.id = ?)
            ''', (f'%{query}%', f'%{query}%', query)).fetchall()
        elif search_type == 'company':
            results = conn.execute('''
                SELECT u.id, u.email, cp.name, cp.hr_contact 
                FROM users u JOIN company_profiles cp ON u.id = cp.user_id 
                WHERE u.role = 'company' AND (cp.name LIKE ? OR u.id = ?)
            ''', (f'%{query}%', query)).fetchall()
        conn.close()
    return render_template('admin_search.html', results=results)

# Company dashboard
@app.route('/company/dashboard')
def company_dashboard():
    if not is_logged_in('company'):
        return redirect(url_for('login'))
    user_id = session['user_id']
    conn = get_db_connection()
    profile = conn.execute('SELECT * FROM company_profiles WHERE user_id = ?', (user_id,)).fetchone()
    drives = conn.execute('SELECT * FROM placement_drives WHERE company_id = ?', (user_id,)).fetchall()
    drive_counts = conn.execute('''
        SELECT status, COUNT(*) AS cnt
        FROM placement_drives
        WHERE company_id = ?
        GROUP BY status
    ''', (user_id,)).fetchall()
    drive_counts = {row['status']: row['cnt'] for row in drive_counts}
    applicants_per_drive = {}
    for drive in drives:
        count = conn.execute('SELECT COUNT(*) FROM applications WHERE drive_id = ?', (drive['id'],)).fetchone()[0]
        applicants_per_drive[drive['id']] = count
    conn.close()
    return render_template(
        'company_dashboard.html',
        profile=profile,
        drives=drives,
        applicants_per_drive=applicants_per_drive,
        drive_counts=drive_counts,
    )


@app.route('/company/profile/edit', methods=['GET', 'POST'])
def company_edit_profile():
    if not is_logged_in('company'):
        return redirect(url_for('login'))
    user_id = session['user_id']
    conn = get_db_connection()
    profile = conn.execute('SELECT * FROM company_profiles WHERE user_id = ?', (user_id,)).fetchone()
    if request.method == 'POST':
        name = request.form['name']
        hr_contact = request.form['hr_contact']
        website = request.form['website']
        conn.execute(
            'UPDATE company_profiles SET name = ?, hr_contact = ?, website = ? WHERE user_id = ?',
            (name, hr_contact, website, user_id),
        )
        conn.commit()
        conn.close()
        flash('Profile updated.', 'success')
        return redirect(url_for('company_dashboard'))
    conn.close()
    return render_template('company_edit_profile.html', profile=profile)

# Company create drive
@app.route('/company/drive/create', methods=['GET', 'POST'])
def company_create_drive():
    if not is_logged_in('company'):
        return redirect(url_for('login'))
    if request.method == 'POST':
        title = request.form['title']
        description = request.form['description']
        eligibility = request.form['eligibility']
        deadline = request.form['deadline']
        location = request.form.get('location')
        salary = request.form.get('salary')
        openings = request.form.get('openings')
        openings = int(openings) if openings else None
        conn = get_db_connection()
        conn.execute('''
            INSERT INTO placement_drives (company_id, title, description, eligibility, deadline, location, salary, openings) 
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (session['user_id'], title, description, eligibility, deadline, location, salary, openings))
        conn.commit()
        conn.close()
        flash('Drive created. Await admin approval.', 'success')
        return redirect(url_for('company_dashboard'))
    return render_template('company_create_drive.html')

# Company edit drive (similar to create, with prefill)
@app.route('/company/drive/edit/<int:id>', methods=['GET', 'POST'])
def company_edit_drive(id):
    if not is_logged_in('company'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    drive = conn.execute('SELECT * FROM placement_drives WHERE id = ? AND company_id = ?', (id, session['user_id'])).fetchone()
    if not drive:
        conn.close()
        flash('Drive not found.', 'danger')
        return redirect(url_for('company_dashboard'))
    if request.method == 'POST':
        title = request.form['title']
        description = request.form['description']
        eligibility = request.form['eligibility']
        deadline = request.form['deadline']
        location = request.form.get('location')
        salary = request.form.get('salary')
        openings = request.form.get('openings')
        openings = int(openings) if openings else None
        conn.execute('''
            UPDATE placement_drives SET title = ?, description = ?, eligibility = ?, deadline = ?, location = ?, salary = ?, openings = ?, status = 'pending' 
            WHERE id = ?
        ''', (title, description, eligibility, deadline, location, salary, openings, id))
        conn.commit()
        conn.close()
        flash('Drive updated.', 'success')
        return redirect(url_for('company_dashboard'))
    conn.close()
    return render_template('company_edit_drive.html', drive=drive)

# Company delete drive
@app.route('/company/drive/delete/<int:id>')
def company_delete_drive(id):
    if not is_logged_in('company'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    conn.execute('DELETE FROM applications WHERE drive_id = ? AND EXISTS (SELECT 1 FROM placement_drives WHERE id = ? AND company_id = ?)', (id, id, session['user_id']))
    conn.execute('DELETE FROM placement_drives WHERE id = ? AND company_id = ?', (id, session['user_id']))
    conn.commit()
    conn.close()
    flash('Drive deleted.', 'danger')
    return redirect(url_for('company_dashboard'))

# Company close drive
@app.route('/company/drive/close/<int:id>')
def company_close_drive(id):
    if not is_logged_in('company'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    conn.execute("UPDATE placement_drives SET status = 'closed' WHERE id = ? AND company_id = ?", (id, session['user_id']))
    conn.commit()
    conn.close()
    flash('Drive closed.', 'warning')
    return redirect(url_for('company_dashboard'))

# Company view applications
@app.route('/company/applications/<int:drive_id>')
def company_applications(drive_id):
    if not is_logged_in('company'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    applications = conn.execute('''
        SELECT a.id, a.student_id AS student_id, a.status, sp.name, sp.contact, sp.resume, u.email
        FROM applications a 
        JOIN student_profiles sp ON a.student_id = sp.user_id 
        JOIN users u ON a.student_id = u.id 
        WHERE a.drive_id = ? AND EXISTS (SELECT 1 FROM placement_drives WHERE id = ? AND company_id = ?)
    ''', (drive_id, drive_id, session['user_id'])).fetchall()
    conn.close()
    return render_template('company_applications.html', applications=applications, drive_id=drive_id)

# Company update application status
@app.route('/company/application/update/<int:app_id>/<string:status>')
def company_update_application(app_id, status):
    if not is_logged_in('company'):
        return redirect(url_for('login'))
    if status not in ['shortlisted', 'selected', 'rejected']:
        flash('Invalid status.', 'danger')
        return redirect(url_for('company_dashboard'))
    conn = get_db_connection()
    conn.execute('''
        UPDATE applications SET status = ? 
        WHERE id = ? AND EXISTS (
            SELECT 1 FROM placement_drives pd 
            WHERE pd.id = applications.drive_id AND pd.company_id = ?
        )
    ''', (status, app_id, session['user_id']))
    conn.commit()
    conn.close()
    flash('Application status updated.', 'success')
    return redirect(request.referrer or url_for('company_dashboard'))

# Student dashboard
@app.route('/student/dashboard')
def student_dashboard():
    if not is_logged_in('student'):
        return redirect(url_for('login'))
    user_id = session['user_id']
    conn = get_db_connection()
    profile = ensure_student_profile(conn, user_id)
    today = datetime.now().date().isoformat()
    approved_drives = conn.execute(
        '''
        SELECT pd.*, cp.name AS company_name
        FROM placement_drives pd
        JOIN company_profiles cp ON pd.company_id = cp.user_id
        WHERE pd.status = 'approved' AND pd.deadline >= ?
        ORDER BY pd.deadline ASC, pd.id DESC
        ''',
        (today,),
    ).fetchall()
    applied_drive_ids = conn.execute('SELECT drive_id FROM applications WHERE student_id = ?', (user_id,)).fetchall()
    applied_drive_ids = {row['drive_id'] for row in applied_drive_ids}
    applied_drives = conn.execute('''
        SELECT pd.*, a.status, cp.name AS company_name
        FROM placement_drives pd
        JOIN applications a ON pd.id = a.drive_id
        JOIN company_profiles cp ON pd.company_id = cp.user_id
        WHERE a.student_id = ?
    ''', (user_id,)).fetchall()
    conn.close()
    return render_template(
        'student_dashboard.html',
        approved_drives=approved_drives,
        applied_drives=applied_drives,
        applied_drive_ids=applied_drive_ids,
        profile=profile,
    )

# Student apply for drive
@app.route('/student/apply/<int:drive_id>')
def student_apply(drive_id):
    if not is_logged_in('student'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    today = datetime.now().date().isoformat()
    drive = conn.execute(
        "SELECT * FROM placement_drives WHERE id = ? AND status = 'approved' AND deadline >= ?",
        (drive_id, today),
    ).fetchone()
    if not drive:
        conn.close()
        flash('Drive not available.', 'danger')
        return redirect(url_for('student_dashboard'))
    try:
        conn.execute('''
            INSERT INTO applications (student_id, drive_id, application_date) 
            VALUES (?, ?, ?)
        ''', (session['user_id'], drive_id, datetime.now().date()))
        conn.commit()
        flash('Applied successfully.', 'success')
    except sqlite3.IntegrityError:
        flash('You have already applied.', 'warning')
    finally:
        conn.close()
    return redirect(url_for('student_dashboard'))

# Student edit profile
@app.route('/student/profile/edit', methods=['GET', 'POST'])
def student_edit_profile():
    if not is_logged_in('student'):
        return redirect(url_for('login'))
    user_id = session['user_id']
    conn = get_db_connection()
    profile = ensure_student_profile(conn, user_id)
    if request.method == 'POST':
        name = request.form['name']
        contact = request.form['contact']
        department = request.form.get('department')
        year = request.form.get('year')
        cgpa = request.form.get('cgpa')
        cgpa = float(cgpa) if cgpa else None
        skills = request.form.get('skills')
        conn.execute(
            'UPDATE student_profiles SET name = ?, contact = ?, department = ?, year = ?, cgpa = ?, skills = ? WHERE user_id = ?',
            (name, contact, department, year, cgpa, skills, user_id),
        )
        conn.commit()
        conn.close()
        flash('Profile updated.', 'success')
        return redirect(url_for('student_dashboard'))
    conn.close()
    return render_template('student_edit_profile.html', profile=profile)


@app.route('/student/profile')
def student_profile():
    if not is_logged_in('student'):
        return redirect(url_for('login'))
    user_id = session['user_id']
    conn = get_db_connection()
    profile = ensure_student_profile(conn, user_id)
    email = conn.execute('SELECT email FROM users WHERE id = ?', (user_id,)).fetchone()
    conn.close()
    return render_template('student_profile.html', profile=profile, email=email['email'] if email else '')

@app.route('/student/resume/upload', methods=['POST'])
def student_upload_resume():
    if not is_logged_in('student'):
        return redirect(url_for('login'))
    user_id = session['user_id']
    resume = request.files.get('resume')
    if not resume or not resume.filename:
        flash('Please select a resume file to upload.', 'warning')
        return redirect(url_for('student_dashboard'))
    if not allowed_resume_file(resume.filename):
        flash('Invalid resume format. Please upload a PDF/DOC/DOCX file.', 'danger')
        return redirect(url_for('student_dashboard'))

    conn = get_db_connection()
    profile = ensure_student_profile(conn, user_id)

    safe_name = secure_filename(resume.filename)
    timestamp = datetime.now().strftime('%Y%m%d%H%M%S')
    final_name = f"resume_{timestamp}_{safe_name}"

    user_folder = os.path.join(UPLOAD_ROOT, RESUME_SUBDIR, str(user_id))
    os.makedirs(user_folder, exist_ok=True)
    abs_path = os.path.join(user_folder, final_name)
    resume.save(abs_path)

    old_resume = profile['resume'] if profile else None
    if old_resume:
        old_abs = os.path.abspath(os.path.join(UPLOAD_ROOT, old_resume))
        upload_root_abs = os.path.abspath(UPLOAD_ROOT) + os.sep
        if old_abs.startswith(upload_root_abs) and os.path.isfile(old_abs):
            try:
                os.remove(old_abs)
            except OSError:
                pass

    rel_path = os.path.join(RESUME_SUBDIR, str(user_id), final_name)
    conn.execute('UPDATE student_profiles SET resume = ? WHERE user_id = ?', (rel_path, user_id))
    conn.commit()
    conn.close()

    flash('Resume uploaded successfully.', 'success')
    return redirect(url_for('student_dashboard'))

@app.route('/student/resume')
def student_download_resume():
    if not is_logged_in('student'):
        return redirect(url_for('login'))
    user_id = session['user_id']
    conn = get_db_connection()
    profile = ensure_student_profile(conn, user_id)
    conn.close()
    if not profile or not profile['resume']:
        flash('No resume uploaded yet.', 'warning')
        return redirect(url_for('student_dashboard'))

    abs_path = os.path.abspath(os.path.join(UPLOAD_ROOT, profile['resume']))
    upload_root_abs = os.path.abspath(UPLOAD_ROOT) + os.sep
    if not abs_path.startswith(upload_root_abs) or not os.path.isfile(abs_path):
        flash('Resume file not found.', 'danger')
        return redirect(url_for('student_dashboard'))

    directory = os.path.dirname(abs_path)
    filename = os.path.basename(abs_path)
    return send_from_directory(directory, filename, as_attachment=True)


@app.route('/admin/student/<int:student_id>/resume')
def admin_download_student_resume(student_id):
    if not is_logged_in('admin'):
        return redirect(url_for('login'))
    conn = get_db_connection()
    profile = conn.execute('SELECT resume FROM student_profiles WHERE user_id = ?', (student_id,)).fetchone()
    conn.close()
    if not profile or not profile['resume']:
        flash('No resume uploaded for this student.', 'warning')
        return redirect(request.referrer or url_for('admin_students'))

    abs_path = os.path.abspath(os.path.join(UPLOAD_ROOT, profile['resume']))
    upload_root_abs = os.path.abspath(UPLOAD_ROOT) + os.sep
    if not abs_path.startswith(upload_root_abs) or not os.path.isfile(abs_path):
        flash('Resume file not found.', 'danger')
        return redirect(request.referrer or url_for('admin_students'))

    directory = os.path.dirname(abs_path)
    filename = os.path.basename(abs_path)
    return send_from_directory(directory, filename, as_attachment=True)


@app.route('/company/student/<int:student_id>/resume/<int:drive_id>')
def company_download_student_resume(student_id, drive_id):
    if not is_logged_in('company'):
        return redirect(url_for('login'))
    company_id = session['user_id']
    conn = get_db_connection()
    allowed = conn.execute(
        '''
        SELECT 1
        FROM applications a
        JOIN placement_drives pd ON a.drive_id = pd.id
        WHERE a.student_id = ? AND a.drive_id = ? AND pd.company_id = ?
        ''',
        (student_id, drive_id, company_id),
    ).fetchone()
    profile = conn.execute('SELECT resume FROM student_profiles WHERE user_id = ?', (student_id,)).fetchone()
    conn.close()

    if not allowed:
        flash('You are not authorized to view this resume.', 'danger')
        return redirect(request.referrer or url_for('company_dashboard'))
    if not profile or not profile['resume']:
        flash('No resume uploaded for this student.', 'warning')
        return redirect(request.referrer or url_for('company_dashboard'))

    abs_path = os.path.abspath(os.path.join(UPLOAD_ROOT, profile['resume']))
    upload_root_abs = os.path.abspath(UPLOAD_ROOT) + os.sep
    if not abs_path.startswith(upload_root_abs) or not os.path.isfile(abs_path):
        flash('Resume file not found.', 'danger')
        return redirect(request.referrer or url_for('company_dashboard'))

    directory = os.path.dirname(abs_path)
    filename = os.path.basename(abs_path)
    return send_from_directory(directory, filename, as_attachment=True)

# Student view history (same as applied_drives in dashboard)

# Home route
@app.route('/')
def home():
    role = session.get('role')
    if role == 'admin' and is_logged_in('admin'):
        return redirect(url_for('admin_dashboard'))
    if role == 'company' and is_logged_in('company'):
        return redirect(url_for('company_dashboard'))
    if role == 'student' and is_logged_in('student'):
        return redirect(url_for('student_dashboard'))
    return redirect(url_for('login'))

if __name__ == '__main__':
    app.run(debug=True)