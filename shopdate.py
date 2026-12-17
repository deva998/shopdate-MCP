"""Public portable launcher; JD and Alibaba tb packages stay process-isolated."""
import json
import os
from pathlib import Path
import runpy
import sys

ROOT=Path(__file__).resolve().parent


def main():
    if sys.version_info<(3,11):
        raise SystemExit('Python 3.11+ is required')
    if len(sys.argv)<2 or sys.argv[1] not in ('jd','symc','review-brief'):
        print('Usage: shopdate.py <jd|symc|review-brief> <command> [args]\nMCP: shopdate.py <jd|symc> mcp')
        return 0 if len(sys.argv)<2 or sys.argv[1] in ('-h','--help') else 2
    sys.dont_write_bytecode=True
    os.environ['PYTHONDONTWRITEBYTECODE']='1'
    os.environ.setdefault('PYTHONUTF8','1')
    os.environ.setdefault('PYTHONIOENCODING','utf-8')
    if sys.argv[1]=='review-brief':
        if sys.argv[2:]!=['mcp']:
            print('Usage: shopdate.py review-brief mcp')
            return 2
        source=ROOT/'components/review_brief'
        sys.path.insert(0,str(source))
        runpy.run_path(str(source/'server.py'),run_name='__main__')
        return 0
    os.environ.setdefault('TB_STATE_ROOT',str(ROOT/'.local/state'/sys.argv[1]))
    os.environ['SYCM_MODE']='extension'
    os.environ['ALIMAMA_MODE']='extension'
    release=json.loads((ROOT/'release-info.json').read_text(encoding='utf-8'))
    manifest=json.loads((ROOT/'extension/manifest.json').read_text(encoding='utf-8'))
    os.environ['SHOPDATE_PACKAGE_VERSION']=release['package_version']
    os.environ['SHOPDATE_BUNDLED_EXTENSION_VERSION']=manifest['version']
    info=json.loads((ROOT/'extension/bridge-config.json').read_text(encoding='utf-8'))
    for prefix in ('JD','JD_STORES','SYCM','ALIMAMA','TB_ACCOUNT','TB_STORES'):
        os.environ[prefix+'_ONLY_EXTENSION_IDS']=info['extension_id']
    source=ROOT/'components/jd'
    sys.path.insert(0,str(source))
    sys.argv[0]=str(source/'shopdate_cli.py')
    runpy.run_path(sys.argv[0],run_name='__main__')
    return 0


if __name__=='__main__':
    raise SystemExit(main())
