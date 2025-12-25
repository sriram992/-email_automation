"""
AutoGen 0.4.x (AG2) Multi-Agent Email Processing System
Enhanced with SQL Workload Management, Date Awareness, and Text Polishing
"""

import os
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv
import json
import asyncio
from datetime import datetime

# AutoGen 0.4.x imports
from autogen_agentchat.agents import AssistantAgent
from autogen_agentchat.messages import TextMessage

# Qdrant and embeddings
from qdrant_client import QdrantClient
from sentence_transformers import SentenceTransformer
from qdrant_client.models import PointStruct
import uuid

# Google Gemini
import google.generativeai as genai

load_dotenv()

class GeminiClientWrapper:
    """Wrapper to make Gemini work with AutoGen 0.4.x"""
    
    def __init__(self, model_name: str = "models/gemini-flash-latest"):
        genai.configure(api_key=os.getenv('GOOGLE_API_KEY'))
        self.model = genai.GenerativeModel(model_name)
        print(f"  ✓ Initialized Gemini model: {model_name}")
    
    async def create(self, messages, **kwargs):
        try:
            full_prompt = ""
            for msg in messages:
                if hasattr(msg, 'content'):
                    full_prompt += f"{msg.content}\n"
                elif isinstance(msg, dict):
                    full_prompt += f"{msg.get('content', '')}\n"
                else:
                    full_prompt += f"{str(msg)}\n"
            
            # Call Gemini without system_instruction parameter to avoid incompatibility
            response = await asyncio.to_thread(
                self.model.generate_content,
                full_prompt
            )
            
            class GeminiResponse:
                def __init__(self, text):
                    self.content = text
                    self.usage = {'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0}
            
            return GeminiResponse(response.text)
            
        except Exception as e:
            print(f"Gemini API Error: {e}")
            class ErrorResponse:
                def __init__(self, error_msg):
                    self.content = f"Error: {error_msg}"
            return ErrorResponse(str(e))


class EmailAgentSystem:
    """AutoGen 0.4.x Multi-Agent System with SQL-Delegated Workload Management"""
    
    def __init__(self):
        # Database
        self.db_conn = psycopg2.connect(
            dbname=os.getenv('DB_NAME'),
            user=os.getenv('DB_USER'),
            password=os.getenv('DB_PASSWORD'),
            host=os.getenv('DB_HOST'),
            port=os.getenv('DB_PORT')
        )
        
        # Qdrant
        self.qdrant_client = QdrantClient(
            host=os.getenv('QDRANT_HOST', 'localhost'),
            port=int(os.getenv('QDRANT_PORT', 6333))
        )
        self.embedding_model = SentenceTransformer('all-MiniLM-L6-v2')
        self.collection_name = "email_embeddings"
        
        # Gemini
        self.gemini_client = GeminiClientWrapper(model_name="models/gemini-flash-latest")
        
        # Setup agents
        self.setup_agents()

        # ✅ SQL: Clean up old workloads on startup using the Stored Procedure
        self.cleanup_workloads()
    
    def cleanup_workloads(self):
        """Call SQL function to clean up expired workloads."""
        try:
            cursor = self.db_conn.cursor(cursor_factory=RealDictCursor)
            cursor.execute("SELECT * FROM cleanup_expired_workloads()")
            results = cursor.fetchall()
            self.db_conn.commit()
            cursor.close()
            
            if results:
                print(f"✓ Database cleaned up {len(results)} team members (Sliding Window)")
        except Exception as e:
            print(f"Error cleaning workloads: {e}")
            self.db_conn.rollback()

    def setup_agents(self):
        """Setup AutoGen agents"""
        self.categorizer = AssistantAgent(
            name="EmailCategorizer",
            model_client=self.gemini_client,
            system_message="""You are an email categorizer. Respond EXACTLY in this format:
CATEGORY: [sales_inquiry, technical_support, billing_inquiry, job_application, general_inquiry]
PRIORITY: [high, medium, low]
CONFIDENCE: [0.0-1.0]
REASONING: [explanation]"""
        )
        
        self.reply_writer = AssistantAgent(
            name="ReplyWriter",
            model_client=self.gemini_client,
            # ✅ FIXED: Explicit instructions to prevent broken lines
            system_message="""You are a professional email reply writer.
CRITICAL FORMATTING RULES:
1. Write in STANDARD PARAGRAPHS only.
2. Do NOT use bullet points unless listing specific items.
3. Do NOT break sentences into separate lines. Keep sentences flowing together.
4. Write ONLY the email body text."""
        )
        
        self.assigner = AssistantAgent(
            name="TeamAssigner",
            model_client=self.gemini_client,
            system_message="""Assign based on availability. Respond EXACTLY in this format:
ASSIGNED_TO_EMAIL: [email]
ASSIGNED_TO_NAME: [name]
CONFIDENCE: [0.0-1.0]
REASONING: [explanation]"""
        )
    
    def get_similar_emails_from_qdrant(self, email):
        """Retrieve similar emails from Qdrant"""
        try:
            text = f"{email['subject']} {email['body']}"
            query_vector = self.embedding_model.encode(text).tolist()
            search_results = self.qdrant_client.search(
                collection_name=self.collection_name,
                query_vector=query_vector,
                limit=3,
                query_filter={"must": [{"key": "is_historical", "match": {"value": True}}]}
            )
            return [{'subject': res.payload.get('subject'), 'category': res.payload.get('category'), 'assigned_to': res.payload.get('assigned_to'), 'score': res.score} for res in search_results]
        except Exception:
            return []

    def save_processed_email_to_qdrant(self, email, category, priority, assigned_to):
        """
        After processing, save this email to Qdrant so it becomes 
        'Historical Context' for future emails.
        """
        try:
            text = f"{email['subject']} {email['body']}"
            embedding = self.embedding_model.encode(text).tolist()
            
            payload = {
                'email_id': email['email_id'],
                'subject': email['subject'],
                'body': email['body'],
                'category': category,
                'priority': priority,
                'assigned_to': assigned_to,
                'is_historical': True # <--- CRITICAL: Mark as historical
            }
            
            point = PointStruct(
                id=str(uuid.uuid4()),
                vector=embedding,
                payload=payload
            )
            
            self.qdrant_client.upsert(
                collection_name=self.collection_name,
                points=[point]
            )
            print("✓ Saved embedding to Qdrant (History updated)")
        except Exception as e:
            print(f"Error saving to Qdrant: {e}")        
    
    def get_unprocessed_emails(self):
        """Fetch unprocessed emails"""
        cursor = self.db_conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute("SELECT * FROM emails WHERE status = 'pending' ORDER BY received_at DESC LIMIT 10")
        emails = cursor.fetchall()
        cursor.close()
        return emails
    
    def get_available_team_members(self, category=None):
        """
        ✅ Fetch available team members using SQL Function.
        Delegates 'Sliding Window' and 'Specialization Sorting' to the Database.
        """
        cursor = self.db_conn.cursor(cursor_factory=RealDictCursor)
        cursor.execute("SELECT * FROM get_available_team_members(%s)", (category,))
        members = cursor.fetchall()
        cursor.close()
        return members
    
    # --- Parsing Helpers ---
    def parse_categorization(self, text):
        result = {'category': 'general_inquiry', 'priority': 'medium', 'confidence': 0.5}
        for line in text.strip().split('\n'):
            if ':' in line:
                key, value = line.split(':', 1)
                if 'CATEGORY' in key.upper(): result['category'] = value.strip().lower()
                elif 'PRIORITY' in key.upper(): result['priority'] = value.strip().lower()
                elif 'CONFIDENCE' in key.upper(): 
                    try: result['confidence'] = float(value.strip())
                    except: pass
        return result

    def parse_assignment(self, text):
        result = {}
        for line in text.strip().split('\n'):
            if ':' in line:
                key, value = line.split(':', 1)
                if 'EMAIL' in key.upper(): result['assigned_to_email'] = value.strip()
                elif 'NAME' in key.upper(): result['assigned_to_name'] = value.strip()
                elif 'CONFIDENCE' in key.upper():
                    try: result['confidence'] = float(value.strip())
                    except: pass
        return result if 'assigned_to_email' in result else None

    # --- Async Agent Functions ---
    async def categorize_email_async(self, email, similar):
        prompt = f"Categorize:\nSubject: {email['subject']}\nBody: {email['body'][:400]}"
        try:
            response = await self.categorizer.on_messages([TextMessage(content=prompt, source="user")], cancellation_token=None)
            return self.parse_categorization(response.chat_message.content)
        except:
            return {'category': 'general_inquiry', 'priority': 'medium', 'confidence': 0.5}

    async def generate_reply_async(self, email, category, similar):
        """Generate reply with AutoGen agent - FIXED for Dates and Formatting"""
        
        # 1. ✅ Get today's date (Fixes the [Date] placeholder)
        current_date = datetime.now().strftime("%A, %B %d, %Y")
        
        # 2. Explicit Prompt with Date and Formatting Rules
        prompt = f"""Task: Write a professional email reply.

Current Date: {current_date}

Incoming Email Details:
- From: {email['sender_name']}
- Subject: {email['subject']}
- Category: {category}
- Content: {email['body'][:500]}

INSTRUCTIONS:
1. Address the user as "{email['sender_name']}".
2. NO PLACEHOLDERS. Use {current_date} for dates.
3. STRICT LENGTH LIMIT: Maximum 3-4 sentences. Under 60 words.
4. NO FLUFF: Do not say "I hope this email finds you well." Get straight to the point.
5. FORMAT: Standard paragraph only. Do not break sentences into new lines..
6. Tone: Warm and professional.

Write the reply body now:"""
        
        try:
            response = await self.reply_writer.on_messages(
                [TextMessage(content=prompt, source="user")],
                cancellation_token=None
            )
            
            raw_text = response.chat_message.content if hasattr(response, 'chat_message') else str(response)
            
            # 3. ✅ TEXT POLISHER 
            lines = raw_text.split('\n')
            cleaned_paragraphs = []
            buffer = ""

            for line in lines:
                line = line.strip()
                if not line: 
                    if buffer: 
                        cleaned_paragraphs.append(buffer)
                        buffer = ""
                    continue
                if buffer: buffer += " " + line
                else: buffer = line
                    
            if buffer: cleaned_paragraphs.append(buffer)
            final_text = "\n\n".join(cleaned_paragraphs)
            
            return final_text
            
        except Exception as e:
            print(f"Reply generation error: {e}")
            return "Thank you for your message. We will respond shortly."

    async def assign_email_async(self, email, category, team_members, similar):
        team_info = "\n".join([f"- {t['name']} ({t['email']}) - {t['specialization']} - Load: {t['current_load']}" for t in team_members])
        prompt = f"Assign this {category} email.\nAvailable Team:\n{team_info}"
        try:
            response = await self.assigner.on_messages([TextMessage(content=prompt, source="user")], cancellation_token=None)
            return self.parse_assignment(response.chat_message.content)
        except:
            return None

    def update_email_in_database(self, email_id, category, priority, assigned_to, reply_text, confidence_scores):
        """
        ✅ Update database.
        The SQL Trigger 'trigger_update_workload' detects the INSERT into 'email_assignments'
        and updates the team member's load automatically.
        """
        cursor = self.db_conn.cursor()
        try:
            # 1. Update Email
            cursor.execute("""
                UPDATE emails SET category = %s, priority = %s, assigned_to = %s, 
                status = 'processed', updated_at = NOW() WHERE email_id = %s
            """, (category, priority, assigned_to, email_id))
            
            # 2. Save Reply
            cursor.execute("INSERT INTO email_replies (email_id, reply_body) VALUES (%s, %s)", (email_id, reply_text))
            
            # 3. Save Assignment (This fires the SQL Trigger)
            cursor.execute("""
                INSERT INTO email_assignments (email_id, assigned_to_email, assignment_reason, assigned_at)
                VALUES (%s, %s, %s, NOW())
            """, (email_id, assigned_to, f"AutoGen (confidence: {confidence_scores.get('assignment', 0):.2f})"))
            
            self.db_conn.commit()
            cursor.close()
        except Exception as e:
            print(f"Error updating DB: {e}")
            self.db_conn.rollback()

    async def process_single_email(self, email):
        """Process one email with dynamic team fetching"""
        print(f"\nSubject: {email['subject']}")
        
        # 1. Qdrant Search
        similar = self.get_similar_emails_from_qdrant(email)
        
        # 2. Categorize
        print("🤖 Categorizing...")
        cat = await self.categorize_email_async(email, similar)
        print(f"✓ Category: {cat['category']}")
        
        # 3. Generate Reply (Now with Polished Text & Real Dates)
        print("🤖 Generating Reply...")
        reply = await self.generate_reply_async(email, cat['category'], similar)
        
        # 4. ✅ FETCH TEAM (Smart SQL Fetch)
        print("🤖 Fetching Available Team (SQL Sliding Window)...")
        team_members = self.get_available_team_members(category=cat['category'])
        
        if not team_members:
            print("⚠️ No team members available! (All capacities full)")
            return

        # 5. Assign
        print("🤖 Assigning...")
        assign = await self.assign_email_async(email, cat['category'], team_members, similar)
        
        if assign:
            print(f"✓ Assigned to: {assign['assigned_to_name']}")
            self.update_email_in_database(
                email['email_id'], cat['category'], cat['priority'],
                assign['assigned_to_email'], reply,
                {'categorization': cat['confidence'], 'assignment': assign['confidence']}
            )
            print("✓ Database Updated (Trigger handled workload)")

            self.save_processed_email_to_qdrant(
                email, 
                cat['category'], 
                cat['priority'], 
                assign['assigned_to_email']
            )
            print("✓ Qdrant Memory Updated")



    async def process_emails_async(self):
        print("\n" + "="*50)
        print("AUTOGEN 0.4.x + SQL DELEGATION SYSTEM")
        print("="*50 + "\n")
        
        emails = self.get_unprocessed_emails()
        if not emails:
            print("No emails to process.")
            return
            
        print(f"📧 Processing {len(emails)} emails...\n")
        
        for email in emails:
            await self.process_single_email(email)
        
        print("\n✅ Batch Complete")

    def process_emails(self):
        asyncio.run(self.process_emails_async())
    
    def close(self):
        self.db_conn.close()

if __name__ == "__main__":
    system = EmailAgentSystem()
    system.process_emails()
    system.close()