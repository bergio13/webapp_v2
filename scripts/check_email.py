"""Quick CLI tool to test your email provider configuration from .env."""
import argparse


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recipient", help="Email address that will receive the test message.")
    recipient = parser.parse_args().recipient

    from app import create_app
    from auth.restore import build_reset_url, send_email_direct
    from config import Config

    print("========================================")
    print("        Kineto Email Sender Test        ")
    print("========================================")
    print(f"BREVO API KEY  : {'Set' if Config.BREVO_API_KEY else 'Not set'}")
    print(f"SENDER         : {Config.MAIL_DEFAULT_SENDER}")
    print(f"TARGET INBOX   : {recipient}")
    print("========================================\n")

    app = create_app()
    with app.test_request_context():
        sample_url = build_reset_url("test-token-abcdef123456")
        print(f"Sending test email with reset URL:\n{sample_url}\n")

        success = send_email_direct(app, recipient, sample_url)

        if success:
            print("\n✓ SUCCESS: Test email was dispatched! Please check your inbox (and spam folder).")
        else:
            print("\n✗ FAILED: Email could not be sent. Check the error logs above.")

if __name__ == "__main__":
    main()
