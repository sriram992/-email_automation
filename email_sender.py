import os
import base64
import psycopg2
from psycopg2.extras import RealDictCursor
from email.mime.text import MIMEText
from gmail_auth import get_gmail_service
from dotenv import load_dotenv

load_dotenv()

class EmailSender:
    def __init__(self):
        self.gmail_service = get_gmail_service()
        self.db_conn = psycopg2.connect(
            dbname=os.getenv('DB_NAME'),
            user=os.getenv('DB_USER'),
            password=os.getenv('DB_PASSWORD'),
            host=os.getenv('DB_HOST'),
            port=os.getenv('DB_PORT')
        )
    
    def is_automated_email(self, email_address):
        """Check if email is from automated system"""
        automated_senders = [
            'mailer-daemon',
            'postmaster',
            'noreply',
            'no-reply',
            'donotreply',
            'do-not-reply',
            'daemon',
            'bounce'
        ]
        
        email_lower = email_address.lower()
        return any(sender in email_lower for sender in automated_senders)
    
    def create_message(self, to, subject, body, in_reply_to=None, references=None):
        """Create email message"""
        message = MIMEText(body)
        message['to'] = to
        message['subject'] = subject
        
        # Add threading headers if available
        if in_reply_to:
            message['In-Reply-To'] = in_reply_to
        if references:
            message['References'] = references
        
        raw_message = base64.urlsafe_b64encode(message.as_bytes()).decode('utf-8')
        
        return {'raw': raw_message}
    
    def send_email(self, to, subject, body, thread_id=None, message_id=None):
        """Send email via Gmail API"""
        try:
            # Don't send to automated email addresses
            if self.is_automated_email(to):
                print(f"  ⚠️ Skipping automated email address: {to}")
                return None
            
            # Create message with threading info
            message = self.create_message(
                to=to,
                subject=subject,
                body=body,
                in_reply_to=message_id,
                references=message_id
            )
            
            # Add thread ID if available (but don't fail if invalid)
            if thread_id:
                message['threadId'] = thread_id
            
            sent_message = self.gmail_service.users().messages().send(
                userId='me',
                body=message
            ).execute()
            
            print(f"  ✓ Email sent to {to}")
            return sent_message
            
        except Exception as e:
            print(f"  ✗ Error sending email to {to}: {e}")
            return None
    
    def get_email_message_id(self, gmail_msg_id):
        """Get RFC822 Message-ID from Gmail message"""
        try:
            message = self.gmail_service.users().messages().get(
                userId='me',
                id=gmail_msg_id,
                format='metadata',
                metadataHeaders=['Message-ID']
            ).execute()
            
            headers = message.get('payload', {}).get('headers', [])
            for header in headers:
                if header['name'] == 'Message-ID':
                    return header['value']
            
            return None
        except Exception as e:
            print(f"  ⚠️ Could not get Message-ID: {e}")
            return None
    
    def send_pending_replies(self):
        """Send all pending email replies"""
        cursor = self.db_conn.cursor(cursor_factory=RealDictCursor)
        
        # Get emails with replies that haven't been sent
        query = """
        SELECT 
            e.email_id,
            e.sender_email,
            e.sender_name,
            e.subject,
            e.assigned_to,
            r.reply_body,
            a.assigned_to_email,
            tm.name as assigned_to_name
        FROM emails e
        JOIN email_replies r ON e.email_id = r.email_id
        LEFT JOIN email_assignments a ON e.email_id = a.email_id
        LEFT JOIN team_members tm ON a.assigned_to_email = tm.email
        WHERE e.reply_sent = FALSE
        ORDER BY e.received_at DESC
        """
        
        cursor.execute(query)
        pending_replies = cursor.fetchall()
        
        print(f"\n{'='*70}")
        print(f"SENDING EMAIL REPLIES")
        print(f"{'='*70}\n")
        print(f"Found {len(pending_replies)} pending replies\n")
        
        sent_count = 0
        skipped_count = 0
        failed_count = 0
        
        for idx, reply in enumerate(pending_replies, 1):
            print(f"\n[{idx}/{len(pending_replies)}] Processing...")
            print(f"  To: {reply['sender_email']}")
            print(f"  Subject: Re: {reply['subject']}")
            
            # Check if it's an automated email
            if self.is_automated_email(reply['sender_email']):
                print(f"  ⚠️ Skipping automated/system email")
                skipped_count += 1
                
                # Mark as sent anyway so we don't keep trying
                update_cursor = self.db_conn.cursor()
                update_cursor.execute(
                    "UPDATE emails SET reply_sent = TRUE, updated_at = NOW() WHERE email_id = %s",
                    (reply['email_id'],)
                )
                self.db_conn.commit()
                update_cursor.close()
                continue
            
            # Get Message-ID for threading
            message_id = self.get_email_message_id(reply['email_id'])
            
            # Send reply to original sender
            subject = f"Re: {reply['subject']}"
            sent = self.send_email(
                to=reply['sender_email'],
                subject=subject,
                body=reply['reply_body'],
                thread_id=reply['email_id'],
                message_id=message_id
            )
            
            if sent:
                sent_count += 1
                
                # Send assignment notification to team member
                if reply['assigned_to_email']:
                    assignment_subject = f"New Assignment: {reply['subject']}"
                    assignment_body = f"""Hello {reply['assigned_to_name']},

A new email has been assigned to you:

From: {reply['sender_name']} <{reply['sender_email']}>
Subject: {reply['subject']}

An automated reply has been sent to the sender. Please follow up as needed.

Best regards,
Email Agent System
"""
                    
                    notification_sent = self.send_email(
                        to=reply['assigned_to_email'],
                        subject=assignment_subject,
                        body=assignment_body
                    )
                    
                    if notification_sent:
                        print(f"  ✓ Assignment notification sent to {reply['assigned_to_name']}")
                
                # Update database
                update_cursor = self.db_conn.cursor()
                update_cursor.execute(
                    "UPDATE emails SET reply_sent = TRUE, updated_at = NOW() WHERE email_id = %s",
                    (reply['email_id'],)
                )
                self.db_conn.commit()
                update_cursor.close()
                
                print(f"  ✓ Reply sent successfully")
            else:
                failed_count += 1
                print(f"  ✗ Failed to send reply")
        
        cursor.close()
        
        print(f"\n{'='*70}")
        print(f"SENDING COMPLETED")
        print(f"{'='*70}")
        print(f"  ✓ Sent: {sent_count}")
        print(f"  ⚠️ Skipped (automated): {skipped_count}")
        print(f"  ✗ Failed: {failed_count}")
        print(f"{'='*70}\n")
    
    def close(self):
        """Close database connection"""
        self.db_conn.close()

# Main execution
if __name__ == "__main__":
    sender = EmailSender()
    sender.send_pending_replies()
    sender.close()