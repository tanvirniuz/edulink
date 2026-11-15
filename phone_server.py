"""Opt-in authenticated API for the native phone app. Never opens a public tunnel."""
import argparse
import ipaddress
from pathlib import Path
import secrets


def load_token(path):
    path = Path(path)
    if path.exists():
        token = path.read_text(encoding="utf-8").strip()
        if len(token) < 32:
            raise ValueError("Access key file is invalid; use a key of at least 32 characters")
        return token
    path.parent.mkdir(parents=True, exist_ok=True)
    token = secrets.token_urlsafe(32)
    # Exclusive creation prevents two launchers from overwriting different keys.
    try:
        with path.open("x", encoding="utf-8") as out:
            out.write(token + "\n")
    except FileExistsError:
        return load_token(path)
    return token


def main():
    from dotenv import load_dotenv
    import uvicorn
    from core.web_app import create_app
    root = Path(__file__).resolve().parent
    load_dotenv(root / ".env")
    ap = argparse.ArgumentParser(description="EduLink authenticated iPhone companion API")
    ap.add_argument("--host", default="127.0.0.1", help="Laptop private Wi-Fi IPv4 address for phone access")
    ap.add_argument("--port", type=int, default=8091)
    ap.add_argument("--db", default=str(root / "data" / "edulink.db"))
    ap.add_argument("--token-file", default=str(root / "data" / "phone_access.key"))
    ap.add_argument("--cert", help="TLS certificate trusted by the iPhone")
    ap.add_argument("--key", help="TLS private key")
    ap.add_argument("--allow-local-http", action="store_true", help="Unencrypted trusted-Wi-Fi prototype only")
    args = ap.parse_args()
    try:
        address = ipaddress.ip_address(args.host)
        if address.version != 4 or not address.is_private or address.is_unspecified or address.is_multicast:
            raise ValueError("Choose a specific private IPv4 address, not 0.0.0.0 or a public address")
        if bool(args.cert) != bool(args.key):
            raise ValueError("Both --cert and --key are required for HTTPS")
        if not address.is_loopback and not args.cert and not args.allow_local_http:
            raise ValueError("Use HTTPS, or explicitly opt into --allow-local-http on trusted Wi-Fi")
        token = load_token(args.token_file)
    except ValueError as exc:
        ap.error(str(exc))
    scheme = "https" if args.cert else "http"
    print(f"Phone API: {scheme}://{args.host}:{args.port}")
    print(f"Enter the access key from {Path(args.token_file).resolve()} in the phone app. Do not share it.")
    if not args.cert:
        print("Prototype HTTP: traffic is not encrypted. Use only trusted Wi-Fi; HTTPS is recommended.")
    uvicorn.run(create_app(args.db, access_token=token,
        allowed_hosts=[args.host, "localhost", "127.0.0.1"]),
        host=args.host, port=args.port, ssl_certfile=args.cert, ssl_keyfile=args.key,
        access_log=False, log_level="info")


if __name__ == "__main__":
    main()
