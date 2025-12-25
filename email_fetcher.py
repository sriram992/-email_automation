import base64
import re
from datetime import datetime
import psycopg2
from psycopg2.extras import RealDictCursor
from gmail_auth import get_gmail_service
from sentence_transformers import SentenceTransformer

import os
from dotenv import load_dotenv

load_dotenv()

class EmailFetcher:
    def __init__(self):
        self.gmail_service = get_gmail_service()
        self.db_conn = psycopg2.connect(
            dbname=os.getenv('DB_NAME'),
            user=os.getenv('DB_USER'),
            password=os.getenv('DB_PASSWORD'),
            host=os.getenv('DB_HOST'),
            port=os.getenv('DB_PORT')
        )
        
    def fetch_unread_emails(self, max_results=10):
        """Fetch unread emails from Gmail"""
        try:
            results = self.gmail_service.users().messages().list(
                userId='me',
                q='is:unread',
                maxResults=max_results
            ).execute()
            
            messages = results.get('messages', [])
            
            if not messages:
                print("No unread emails found.")
                return []
            
            email_data = []
            for message in messages:
                email_info = self.get_email_details(message['id'])
                if email_info:
                    email_data.append(email_info)
            
            return email_data
            
        except Exception as e:
            print(f"Error fetching emails: {e}")
            return []
        
    def mark_email_as_read(self, email_id):
        """Mark email as read in Gmail after processing"""
        try:
            self.gmail_service.users().messages().modify(
                userId='me',
                id=email_id,
                body={'removeLabelIds': ['UNREAD']}
            ).execute()
            print(f"  ✓ Marked as read in Gmail")
            return True
        except Exception as e:
            print(f"  ✗ Error marking as read: {e}")
            return False    
    
    def get_email_details(self, msg_id):
        """Get detailed information about an email"""
        try:
            message = self.gmail_service.users().messages().get(
                userId='me',
                id=msg_id,
                format='full'
            ).execute()
            
            headers = message['payload']['headers']
            
            # Extract header information
            subject = next((h['value'] for h in headers if h['name'] == 'Subject'), 'No Subject')
            sender = next((h['value'] for h in headers if h['name'] == 'From'), 'Unknown')
            date = next((h['value'] for h in headers if h['name'] == 'Date'), '')
            
            # Extract email body
            body = self.get_email_body(message)
            
            # Parse sender email and name
            sender_email, sender_name = self.parse_sender(sender)
            
            return {
                'email_id': msg_id,
                'sender_email': sender_email,
                'sender_name': sender_name,
                'subject': subject,
                'body': body,
                'received_at': date
            }
            
        except Exception as e:
            print(f"Error getting email details: {e}")
            return None
    
    def get_email_body(self, message):
        """Extract email body from message"""
        try:
            if 'parts' in message['payload']:
                parts = message['payload']['parts']
                data = parts[0]['body'].get('data', '')
            else:
                data = message['payload']['body'].get('data', '')
            
            if data:
                text = base64.urlsafe_b64decode(data).decode('utf-8')
                return text
            return ''
            
        except Exception as e:
            print(f"Error extracting email body: {e}")
            return ''
    
    def parse_sender(self, sender_string):
        """Parse sender string to extract email and name"""
        email_pattern = r'<(.+?)>|(\S+@\S+)'
        name_pattern = r'^(.+?)\s*<'
        
        email_match = re.search(email_pattern, sender_string)
        name_match = re.search(name_pattern, sender_string)
        
        email = email_match.group(1) or email_match.group(2) if email_match else 'unknown@example.com'
        name = name_match.group(1).strip() if name_match else email.split('@')[0]
        
        return email, name
    
    
    def store_email_in_postgres(self, email_info):
        """Store email metadata in PostgreSQL"""
        try:
            cursor = self.db_conn.cursor()
            
            query = """
            INSERT INTO emails (email_id, sender_email, sender_name, subject, body, received_at)
            VALUES (%s, %s, %s, %s, %s, NOW())
            ON CONFLICT (email_id) DO NOTHING
            RETURNING id;
            """
            
            cursor.execute(query, (
                email_info['email_id'],
                email_info['sender_email'],
                email_info['sender_name'],
                email_info['subject'],
                email_info['body']
            ))
            
            result = cursor.fetchone()
            self.db_conn.commit()
            cursor.close()
            
            if result:
                print(f"✓ Stored email in PostgreSQL: {email_info['subject'][:50]}...")
                return True
            else:
                print(f"  Email already exists: {email_info['email_id']}")
                return False
                
        except Exception as e:
            print(f"Error storing email in PostgreSQL: {e}")
            self.db_conn.rollback()
            return False
    
    
    def process_and_store_emails(self, max_results=10):
        """
        ✔ Complete workflow:
        1. Fetch emails
        2. Store with enriched metadata
        3. Mark as read in Gmail ← NEW!
        """
        print("\n" + "="*70)
        print("EMAIL FETCHING AND STORAGE PROCESS")
        print("="*70 + "\n")
    
    # ✔ STEP 1: Fetch emails
        print("[Step 1] Fetching unread emails from Gmail...")
        emails = self.fetch_unread_emails(max_results)
    
        if not emails:
            print("\nNo new emails to process.")
            return
    
        print(f"✓ Fetched {len(emails)} unread emails\n")
    
        for idx, email_info in enumerate(emails, 1):
            print(f"\n{'─'*70}")
            print(f"Processing Email {idx}/{len(emails)}")
            print(f"{'─'*70}")
            print(f"Subject: {email_info['subject']}")
            print(f"From: {email_info['sender_name']} <{email_info['sender_email']}>")
        
        # Check if already processed
            cursor = self.db_conn.cursor()
            cursor.execute(
                "SELECT id FROM emails WHERE email_id = %s",
                (email_info['email_id'],)
            )
            already_exists = cursor.fetchone() is not None
            cursor.close()
        
            if already_exists:
                print("  ⚠️ Email already in database, skipping...")
            # Mark as read anyway to prevent re-fetching
                self.mark_email_as_read(email_info['email_id'])
                continue
        
        
        # Store in PostgreSQL
            print("\n[Step 4] Storing in PostgreSQL...")
            postgres_success = self.store_email_in_postgres(email_info)
        
        
            if postgres_success :
                print("\n✓ Email processed and stored successfully")
            
            # ✔ NEW: Mark as read in Gmail
                print("\n[Step 6] Marking as read in Gmail...")
                self.mark_email_as_read(email_info['email_id'])
    
        print("\n" + "="*70)
        print(f"COMPLETED PROCESSING {len(emails)} EMAILS")
        print("="*70 + "\n")
    
    def close(self):
        """Close database connections"""
        self.db_conn.close()

# Test the fetcher
if __name__ == "__main__":
    fetcher = EmailFetcher()
    fetcher.process_and_store_emails(max_results=5)
    fetcher.close()