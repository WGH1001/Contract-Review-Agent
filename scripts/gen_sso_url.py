# -*- coding: ascii -*-
"""T50 SSO test URL generator (ASCII only, safe for GBK consoles).

Signs an SSO payload with SSO_SECRET, calls POST /api/auth/sso to get a
system token, then prints a ready-to-open URL:
    {base}/login?sso_token={token}

Usage:
    .venv\\Scripts\\python scripts/gen_sso_url.py --secret test123
    .venv\\Scripts\\python scripts/gen_sso_url.py --secret test123 --username admin --role admin
"""
import argparse
import hashlib
import hmac
import json
import time
import urllib.request


def main():
    ap = argparse.ArgumentParser(description='T50 SSO test URL generator')
    ap.add_argument('--secret', required=True, help='must match SSO_SECRET in .env')
    ap.add_argument('--username', default='specialist')
    ap.add_argument('--role', default='specialist', choices=['specialist', 'admin'])
    ap.add_argument('--tenant-id', type=int, default=1)
    ap.add_argument('--base', default='http://127.0.0.1:8000')
    ap.add_argument('--ttl', type=int, default=600, help='seconds until exp')
    args = ap.parse_args()

    exp = int(time.time()) + args.ttl
    msg = '{}|{}|{}|{}'.format(args.username, args.role, args.tenant_id, exp)
    sig = hmac.new(args.secret.encode('utf-8'), msg.encode('utf-8'),
                   hashlib.sha256).hexdigest()
    body = {
        'username': args.username,
        'role': args.role,
        'tenant_id': args.tenant_id,
        'exp': exp,
        'sig': sig,
    }
    req = urllib.request.Request(
        args.base.rstrip('/') + '/api/auth/sso',
        data=json.dumps(body).encode('utf-8'),
        headers={'Content-Type': 'application/json'},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            token = json.load(resp)['token']
    except Exception as e:
        print('[FAIL] SSO request error:', e)
        print('Hint: is the server running? Does .env SSO_SECRET match --secret?')
        return

    print('')
    print('Open this URL in the browser (valid for {} seconds):'.format(args.ttl))
    print('')
    print(args.base.rstrip('/') + '/login?sso_token=' + token)
    print('')
    print('Expected: silent login -> redirect to /dashboard, sso_token stripped from URL.')
    print('Negative test: open the URL again after {}s -> should bounce to /login.'.format(args.ttl))


if __name__ == '__main__':
    main()
