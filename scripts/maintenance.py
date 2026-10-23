# -*- coding: utf-8 -*-
"""maintenance.py - T53 ops maintenance script (pure ASCII, safe by default).

Usage:
    python scripts/maintenance.py --backup-db [--out PATH]
    python scripts/maintenance.py --clean-uploads-days N [--dry-run]
    python scripts/maintenance.py --clean-backups-days N [--dry-run]

Rules:
    - Nothing is deleted unless an explicit --clean-*-days N is given.
    - Upload cleanup ONLY removes orphan files under data/uploads that are NOT
      referenced by any review_tasks.file_path (history tasks keep working).
    - DB backup uses pg_dump via docker exec (NEVER copy the live pgdata dir);
      falls back to SQLite backup API when DATABASE_URL points to sqlite.
"""
import argparse
import datetime
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UPLOADS_DIR = ROOT / 'data' / 'uploads'
BACKUP_DIR = ROOT / 'data' / 'knowledge' / 'backup'
PG_CONTAINER = os.environ.get('PG_CONTAINER', 'contract-review-postgres')
PG_USER = os.environ.get('POSTGRES_USER', 'cra_user')
PG_DB = os.environ.get('POSTGRES_DB', 'contract_review')


def backup_db(out_dir: Path = None) -> str:
    """Dump DB via pg_dump (docker exec) or SQLite backup API. Never copy pgdata."""
    out_dir = out_dir or (ROOT / 'data' / 'backups')
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    db_url = os.environ.get('DATABASE_URL', '')
    if db_url.startswith('postgresql'):
        target = out_dir / f'contract_review_pg_{stamp}.sql'
        cmd = ['docker', 'exec', PG_CONTAINER,
               'pg_dump', '-U', PG_USER, '-d', PG_DB]
        print(f'[backup-db] pg_dump via docker exec ({PG_CONTAINER}) ...')
        with open(target, 'wb') as fh:
            proc = subprocess.run(cmd, stdout=fh, stderr=subprocess.PIPE)
        if proc.returncode != 0:
            print(f'[backup-db] FAILED: {proc.stderr.decode("utf-8", "replace")[:300]}')
            sys.exit(1)
    else:
        import sqlite3
        db_file = ROOT / 'data' / 'enterprise.db'
        if not db_file.is_file():
            print('[backup-db] no sqlite db found; skip')
            sys.exit(1)
        target = out_dir / f'enterprise_backup_{stamp}.db'
        src = sqlite3.connect(str(db_file))
        dst = sqlite3.connect(str(target))
        with dst:
            src.backup(dst)
        dst.close()
        src.close()
    print(f'[backup-db] OK -> {target}')
    return str(target)


def _referenced_upload_paths():
    """Collect basenames referenced by review_tasks across PG or SQLite."""
    refs = set()
    db_url = os.environ.get('DATABASE_URL', '')
    try:
        if db_url.startswith('postgresql'):
            cmd = ['docker', 'exec', PG_CONTAINER, 'psql', '-U', PG_USER,
                   '-d', PG_DB, '-t', '-A', '-c',
                   'SELECT file_path FROM review_tasks']
            out = subprocess.run(cmd, capture_output=True, text=True,
                                 timeout=30)
            for line in (out.stdout or '').splitlines():
                refs.add(os.path.basename(line.strip()))
        else:
            import sqlite3
            db_file = ROOT / 'data' / 'enterprise.db'
            if db_file.is_file():
                conn = sqlite3.connect(str(db_file))
                for (fp,) in conn.execute('SELECT file_path FROM review_tasks'):
                    refs.add(os.path.basename((fp or '').strip()))
                conn.close()
    except Exception as exc:
        print(f'[clean] WARN: cannot read task references ({exc}); abort cleanup')
        sys.exit(1)
    return refs


def clean_uploads(days: int, dry_run: bool) -> None:
    """Delete orphan files (not referenced by any task) older than N days."""
    refs = _referenced_upload_paths()
    cutoff = datetime.datetime.now().timestamp() - days * 86400
    removed = kept = 0
    for f in sorted(UPLOADS_DIR.glob('*')):
        if not f.is_file():
            continue
        if f.name in refs:
            kept += 1
            continue
        if f.stat().st_mtime > cutoff:
            kept += 1
            continue
        # never touch OCR sidecar of a kept file
        if (f.stem + '.ocr.txt') in refs or (f.stem + '.ocr.json') in refs:
            kept += 1
            continue
        if dry_run:
            print(f'[clean-uploads] would remove: {f.name}')
        else:
            f.unlink()
            print(f'[clean-uploads] removed: {f.name}')
        removed += 1
    print(f'[clean-uploads] done: removed={removed} kept={kept} '
          f'(referenced files are never touched)')


def clean_backups(days: int, dry_run: bool) -> None:
    """Delete knowledge backup files older than N days."""
    cutoff = datetime.datetime.now().timestamp() - days * 86400
    removed = 0
    for f in sorted(BACKUP_DIR.glob('*')):
        if f.is_file() and f.stat().st_mtime <= cutoff:
            if dry_run:
                print(f'[clean-backups] would remove: {f.name}')
            else:
                f.unlink()
                print(f'[clean-backups] removed: {f.name}')
            removed += 1
    print(f'[clean-backups] done: removed={removed}')


def main():
    ap = argparse.ArgumentParser(
        description='T53 ops maintenance (safe by default: no deletion '
                    'without an explicit --clean-*-days N)')
    ap.add_argument('--backup-db', action='store_true',
                    help='dump database (pg_dump via docker exec, or sqlite)')
    ap.add_argument('--out', default=None, help='backup output directory')
    ap.add_argument('--clean-uploads-days', type=int, default=None,
                    help='remove orphan upload files older than N days '
                         '(referenced files are always kept)')
    ap.add_argument('--clean-backups-days', type=int, default=None,
                    help='remove knowledge backup files older than N days')
    ap.add_argument('--dry-run', action='store_true',
                    help='list what would be removed, delete nothing')
    ap.add_argument('--pg-container', default=None,
                    help='postgres container name (default: '
                         'contract-review-postgres)')
    args = ap.parse_args()

    if args.pg_container:
        global PG_CONTAINER
        PG_CONTAINER = args.pg_container

    did = False
    if args.backup_db:
        backup_db(Path(args.out) if args.out else None)
        did = True
    if args.clean_uploads_days is not None:
        if args.clean_uploads_days < 1:
            print('[clean-uploads] --clean-uploads-days must be >= 1')
            sys.exit(1)
        clean_uploads(args.clean_uploads_days, args.dry_run)
        did = True
    if args.clean_backups_days is not None:
        if args.clean_backups_days < 1:
            print('[clean-backups] --clean-backups-days must be >= 1')
            sys.exit(1)
        clean_backups(args.clean_backups_days, args.dry_run)
        did = True
    if not did:
        ap.print_help()
        print('\nNOTE: no action given - nothing was done (safe by default).')


if __name__ == '__main__':
    main()
