import time
from main import main

print("🔥 Email Monitor Started - Checking every 20 seconds")
print("Press Ctrl+C to stop\n")

while True:
    try:
        print(f"⏰ [{time.strftime('%H:%M:%S')}] Checking for new emails...")
        main()
        print(f"✅ Done. Waiting 20 seconds...\n")
        time.sleep(20)
    except KeyboardInterrupt:
        print("\n\n🛑 Monitor stopped")
        break
    except Exception as e:
        print(f"❌ Error: {e}")
        time.sleep(20)