import os
from typing import Optional
from supabase import create_client, Client
from dotenv import load_dotenv

load_dotenv()

url: Optional[str] = os.getenv("SUPABASE_URL")
key: Optional[str] = os.getenv("SUPABASE_KEY")

if not url or not key:
    print("Warning: SUPABASE_URL or SUPABASE_KEY not found in environment.")


def create_supabase_client(access_token: Optional[str] = None) -> Client:
    """Create a fresh Supabase client, optionally authenticated with a user JWT."""
    if not url or not key:
        raise ValueError("SUPABASE_URL and SUPABASE_KEY must be set in environment variables.")
    client = create_client(url, key)
    if access_token:
        client.postgrest.auth(access_token)
    return client


supabase: Optional[Client] = create_client(url, key) if url and key else None
