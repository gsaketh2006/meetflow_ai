import os
from typing import Optional
from supabase import create_client, Client
from dotenv import load_dotenv

load_dotenv()


def _get_supabase_credentials():
    url = (os.getenv("SUPABASE_URL") or "").strip()
    key = (os.getenv("SUPABASE_KEY") or "").strip()
    return url, key


def create_supabase_client(access_token: Optional[str] = None) -> Client:
    """Create a fresh Supabase client, optionally authenticated with a user JWT."""
    url, key = _get_supabase_credentials()
    if not url or not key:
        raise ValueError("SUPABASE_URL and SUPABASE_KEY must be set in environment variables.")
    client = create_client(url, key)
    if access_token:
        client.postgrest.auth(access_token)
    return client


supabase: Optional[Client] = None
