#!/usr/bin/env python3
"""One-time helper: sign in to Google in a browser and print a Gmail (read-only) refresh token.

Run from backend/ so the client id/secret come from the 1Password Environment (works on Windows PowerShell too):

    op run --environment x4hvze4kflto5e535y6q5wg7uu -- python scripts/get_gmail_refresh_token.py

Needs GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in the environment (a Desktop-app OAuth client) and
`pip install google-auth-oauthlib` (it is in requirements.txt). Prints only instructions and the refresh token.
"""
import os
import sys

SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]


def get_refresh_token(env=None, flow_cls=None) -> str:
    env = os.environ if env is None else env
    client_id, client_secret = (env.get("GOOGLE_CLIENT_ID") or "").strip(), (env.get("GOOGLE_CLIENT_SECRET") or "").strip()
    if not client_id or not client_secret or client_id.lower().startswith("mock-") or client_secret.lower().startswith("mock-"):
        raise SystemExit("GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET are missing or still placeholders. Run this through:\n"
                         "  op run --environment x4hvze4kflto5e535y6q5wg7uu -- python scripts/get_gmail_refresh_token.py")
    if flow_cls is None:
        try:
            from google_auth_oauthlib.flow import InstalledAppFlow as flow_cls
        except ImportError:
            raise SystemExit("Missing dependency. Run: pip install google-auth-oauthlib   (or pip install -r requirements.txt)")
    config = {"installed": {"client_id": client_id, "client_secret": client_secret,
                            "auth_uri": "https://accounts.google.com/o/oauth2/auth", "token_uri": "https://oauth2.googleapis.com/token",
                            "redirect_uris": ["http://localhost"]}}
    flow = flow_cls.from_client_config(config, SCOPES)
    # access_type=offline + prompt=consent make Google return a refresh token even if you approved this client before
    creds = flow.run_local_server(port=0, access_type="offline", prompt="consent", open_browser=True)
    if not creds.refresh_token:
        raise SystemExit("Google did not return a refresh token. Remove this app at https://myaccount.google.com/permissions and run again.")
    return creds.refresh_token


def main() -> int:
    print("A browser window will open. Sign in with the Gmail account that receives the guest replies and allow read-only access.")
    print("(If Google says the app is not verified: Advanced > continue; your account must be a test user on the OAuth consent screen.)\n")
    token = get_refresh_token()
    print("\nDone. Save this value as GMAIL_REFRESH_TOKEN in the 1Password Environment x4hvze4kflto5e535y6q5wg7uu, then restart the backend:")
    print("\n" + token + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
