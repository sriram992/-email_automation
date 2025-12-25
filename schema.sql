-- Create database
CREATE DATABASE email_tracking_system;

-- Connect to the database
\c email_tracking_system

-- ============================================================================
-- MAIN TABLES
-- ============================================================================

-- Create emails table
CREATE TABLE emails (
    id SERIAL PRIMARY KEY,
    email_id VARCHAR(255) UNIQUE NOT NULL,
    sender_email VARCHAR(255) NOT NULL,
    sender_name VARCHAR(255),
    subject TEXT,
    body TEXT,
    received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    category VARCHAR(100),
    priority VARCHAR(50),
    assigned_to VARCHAR(255),
    status VARCHAR(50) DEFAULT 'pending',
    reply_sent BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- Create individuals/team members table with workload tracking
CREATE TABLE team_members (
    id SERIAL PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    email VARCHAR(255) UNIQUE NOT NULL,
    department VARCHAR(100),
    specialization TEXT[], -- Array of specializations
    max_capacity INT DEFAULT 6, -- Maximum assignments in 30-minute window
    current_load INT DEFAULT 0, -- Current workload (auto-calculated)
    is_available BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP 
);

-- Create email replies table
CREATE TABLE email_replies (
    id SERIAL PRIMARY KEY,
    email_id VARCHAR(255) REFERENCES emails(email_id),
    reply_body TEXT NOT NULL,
    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    sent_by VARCHAR(100) DEFAULT 'AI Agent'
);

-- Create email assignments table with timestamp tracking
CREATE TABLE email_assignments (
    id SERIAL PRIMARY KEY,
    email_id VARCHAR(255) REFERENCES emails(email_id),
    assigned_to_email VARCHAR(255),
    assigned_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP, 
    assignment_reason TEXT,
    status VARCHAR(50) DEFAULT 'assigned',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

-- ============================================================================
-- INDEXES FOR PERFORMANCE
-- ============================================================================

-- Email indexes
CREATE INDEX idx_emails_category ON emails(category);
CREATE INDEX idx_emails_status ON emails(status);
CREATE INDEX idx_emails_assigned_to ON emails(assigned_to);
CREATE INDEX idx_emails_received_at ON emails(received_at);

-- Team member indexes
CREATE INDEX idx_team_members_email ON team_members(email);
CREATE INDEX idx_team_members_available ON team_members(is_available);
CREATE INDEX idx_team_members_load ON team_members(current_load);

-- Assignment indexes - CRITICAL for sliding window performance
CREATE INDEX idx_email_assignments_assigned_to ON email_assignments(assigned_to_email);
CREATE INDEX idx_email_assignments_assigned_at ON email_assignments(assigned_at);
CREATE INDEX idx_email_assignments_window ON email_assignments(assigned_to_email, assigned_at); -- Composite for window queries

-- ============================================================================
-- SLIDING WINDOW WORKLOAD FUNCTIONS
-- ============================================================================

-- Function to calculate current workload within 30-minute window
CREATE OR REPLACE FUNCTION get_current_workload(member_email VARCHAR)
RETURNS INT AS $$
DECLARE
    workload_count INT;
    window_minutes INT := 30;
BEGIN
    SELECT COUNT(*)
    INTO workload_count
    FROM email_assignments
    WHERE assigned_to_email = member_email
    AND assigned_at >= NOW() - INTERVAL '1 minute' * window_minutes;
    
    RETURN COALESCE(workload_count, 0);
END;
$$ LANGUAGE plpgsql;

-- Function to cleanup expired workloads and sync team_members table
CREATE OR REPLACE FUNCTION cleanup_expired_workloads()
RETURNS TABLE(
    member_email VARCHAR,
    old_load INT,
    new_load INT,
    assignments_expired INT
) AS $$
DECLARE
    window_minutes INT := 30;
    cutoff_time TIMESTAMP;
BEGIN
    cutoff_time := NOW() - INTERVAL '1 minute' * window_minutes;
    
    -- Return results showing what changed
    RETURN QUERY
    WITH workload_calc AS (
        SELECT 
            tm.email,
            tm.current_load as old_load,
            COUNT(ea.id)::INT as new_load,
            (tm.current_load - COUNT(ea.id))::INT as expired_count
        FROM team_members tm
        LEFT JOIN email_assignments ea ON tm.email = ea.assigned_to_email
            AND ea.assigned_at >= cutoff_time
        GROUP BY tm.email, tm.current_load
    )
    UPDATE team_members tm
    SET 
        current_load = wc.new_load,
        updated_at = NOW()
    FROM workload_calc wc
    WHERE tm.email = wc.email
    AND tm.current_load != wc.new_load -- Only update if changed
    RETURNING tm.email, wc.old_load, wc.new_load, wc.expired_count;
END;
$$ LANGUAGE plpgsql;

-- Function to get available team members for a specific category
CREATE OR REPLACE FUNCTION get_available_team_members(
    email_category VARCHAR DEFAULT NULL
)
RETURNS TABLE(
    name VARCHAR,
    email VARCHAR,
    department VARCHAR,
    specialization TEXT[],
    max_capacity INT,
    current_load INT,
    available_capacity INT,
    specialization_match BOOLEAN,
    last_assignment TIMESTAMP
) AS $$
DECLARE
    window_minutes INT := 30;
    cutoff_time TIMESTAMP;
BEGIN
    cutoff_time := NOW() - INTERVAL '1 minute' * window_minutes;
    
    RETURN QUERY
    SELECT 
        tm.name,
        tm.email,
        tm.department,
        tm.specialization,
        tm.max_capacity,
        COUNT(ea.id)::INT as current_load,
        (tm.max_capacity - COUNT(ea.id))::INT as available_capacity,
        (email_category = ANY(tm.specialization))::BOOLEAN as specialization_match,
        MAX(ea.assigned_at) as last_assignment
    FROM team_members tm
    LEFT JOIN email_assignments ea ON tm.email = ea.assigned_to_email
        AND ea.assigned_at >= cutoff_time
    WHERE tm.is_available = TRUE
    GROUP BY tm.name, tm.email, tm.department, tm.specialization, tm.max_capacity
    HAVING COUNT(ea.id) < tm.max_capacity -- Only return members with capacity
    ORDER BY 
        (email_category = ANY(tm.specialization))::INT DESC, -- Specialization match first
        COUNT(ea.id) ASC, -- Then by lowest load
        tm.name ASC;
END;
$$ LANGUAGE plpgsql;

-- Trigger to automatically update team_member workload on assignment
CREATE OR REPLACE FUNCTION update_team_member_workload()
RETURNS TRIGGER AS $$
BEGIN
    -- Increment workload when new assignment is created
    IF (TG_OP = 'INSERT') THEN
        UPDATE team_members
        SET 
            current_load = get_current_workload(NEW.assigned_to_email),
            updated_at = NOW()
        WHERE email = NEW.assigned_to_email;
    END IF;
    
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER trigger_update_workload
AFTER INSERT ON email_assignments
FOR EACH ROW
EXECUTE FUNCTION update_team_member_workload();

-- ============================================================================
-- VIEWS FOR MONITORING
-- ============================================================================

-- Real-time view of team workload status
CREATE OR REPLACE VIEW team_workload_status AS
SELECT 
    tm.name,
    tm.email,
    tm.department,
    tm.specialization,
    tm.max_capacity,
    COUNT(ea.id) as current_load_30min,
    tm.current_load as stored_load,
    (tm.max_capacity - COUNT(ea.id)) as available_capacity,
    tm.is_available,
    MAX(ea.assigned_at) as last_assignment,
    tm.updated_at as last_sync,
    CASE 
        WHEN COUNT(ea.id) >= tm.max_capacity THEN '🔴 AT CAPACITY'
        WHEN COUNT(ea.id) >= tm.max_capacity * 0.75 THEN '🟡 HIGH LOAD'
        WHEN COUNT(ea.id) > 0 THEN '🟢 AVAILABLE'
        ELSE '⚪ IDLE'
    END as status
FROM team_members tm
LEFT JOIN email_assignments ea ON tm.email = ea.assigned_to_email
    AND ea.assigned_at >= NOW() - INTERVAL '30 minutes'
GROUP BY tm.name, tm.email, tm.department, tm.specialization, 
         tm.max_capacity, tm.current_load, tm.is_available, tm.updated_at
ORDER BY current_load_30min DESC, tm.name ASC;

-- View for assignments expiring soon (within 5 minutes)
CREATE OR REPLACE VIEW expiring_assignments AS
SELECT 
    ea.assigned_to_email,
    tm.name,
    e.subject,
    e.category,
    ea.assigned_at,
    EXTRACT(EPOCH FROM (ea.assigned_at + INTERVAL '30 minutes' - NOW()))/60 as minutes_until_expiry
FROM email_assignments ea
JOIN team_members tm ON ea.assigned_to_email = tm.email
JOIN emails e ON ea.email_id = e.email_id
WHERE ea.assigned_at >= NOW() - INTERVAL '30 minutes'
  AND ea.assigned_at < NOW() - INTERVAL '25 minutes' -- Expiring in next 5 minutes
ORDER BY minutes_until_expiry ASC;

-- View for assignments within current window
CREATE OR REPLACE VIEW active_assignments AS
SELECT 
    tm.name,
    tm.email as assigned_to,
    e.email_id,
    e.subject,
    e.category,
    e.priority,
    e.sender_email,
    ea.assigned_at,
    EXTRACT(EPOCH FROM (NOW() - ea.assigned_at))/60 as minutes_ago,
    EXTRACT(EPOCH FROM (ea.assigned_at + INTERVAL '30 minutes' - NOW()))/60 as minutes_remaining
FROM email_assignments ea
JOIN team_members tm ON ea.assigned_to_email = tm.email
JOIN emails e ON ea.email_id = e.email_id
WHERE ea.assigned_at >= NOW() - INTERVAL '30 minutes'
ORDER BY ea.assigned_at DESC;

-- ============================================================================
-- SAMPLE DATA
-- ============================================================================

-- Insert sample team members
INSERT INTO team_members (name, email, department, specialization, max_capacity) VALUES
('VAMSI', 'vamsi202001837@gmail.com', 'Sales', 
 ARRAY['sales_inquiry', 'product_inquiry', 'pricing', 'demo_request'], 6),
('Pawan Kalyan', 'jagadeeppenmetsa@gmail.com', 'Support', 
 ARRAY['technical_support', 'bug_report', 'account_issue', 'general_inquiry'], 6),
('Satwik', 'satwik.chowdary77@gmail.com', 'Billing', 
 ARRAY['billing_inquiry', 'invoice', 'payment'], 6),
('Pro Max', 'cvk2713@gmail.com', 'HR', 
 ARRAY['job_application', 'recruitment', 'hr_inquiry'], 6);