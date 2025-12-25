#!/usr/bin/env python3
"""
Email Agent System with Qdrant Similarity Search
Complete workflow for email processing with semantic search
"""

import time
from email_fetcher import EmailFetcher
from autogen_email_agents import EmailAgentSystem
from email_sender import EmailSender

def print_banner(text):
    """Print formatted banner"""
    print("\n" + "="*70)
    print(" " * ((70 - len(text)) // 2) + text)
    print("="*70 + "\n")

def main():
    print_banner("EMAIL AGENT SYSTEM WITH QDRANT")
    
    # Step 1: Fetch new emails and find similar ones
    print("STEP 1: Fetching emails and searching for similar historical emails")
    print("-"*70)
    fetcher = EmailFetcher()
    fetcher.process_and_store_emails(max_results=5)
    fetcher.close()
    
    time.sleep(2)
    
    # Step 2: Process emails with AutoGen agents using similarity context
    print("\nSTEP 2: Processing with AutoGen agents (using Qdrant similarity)")
    print("-"*70)
    agent_system = EmailAgentSystem()
    agent_system.process_emails()
    agent_system.close()
    
    time.sleep(2)
    
    # Step 3: Send replies and notifications
    print("\nSTEP 3: Sending email replies and team assignments")
    print("-"*70)
    sender = EmailSender()
    sender.send_pending_replies()
    sender.close()
    
    print_banner("PROCESS COMPLETED SUCCESSFULLY")
    print("\n✔ All steps completed:")
    print("  1. Emails fetched and embeddings generated (384-dim)")
    print("  2. Similar emails found using Qdrant vector search")
    print("  3. Categories, priorities, and assignments determined using similarity")
    print("  4. Replies generated with context from similar emails")
    print("  5. Notifications sent to assigned team members\n")

if __name__ == "__main__":
    main()