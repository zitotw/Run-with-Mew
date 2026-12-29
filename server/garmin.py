"""Private Mac login and read-only Garmin integration. No secrets on MCP stdio."""
from types import SimpleNamespace
from urllib.parse import urlsplit
import fcntl
import hashlib
import re
import platform
import sysconfig
import json
import logging
import math
import os
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path.home() / "Library/Application Support/MarathonCoach/garmin"
AUTH = ROOT / "session"
STATUS = ROOT / "status.json"
LOCK = ROOT / "operation.lock"
HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
from publish import CoachError
logging.disable(logging.CRITICAL)
GARMIN_HOSTS = {f'{service}.{domain}' for domain in ('garmin.com','garmin.cn')
               for service in ('sso','connect','connectapi','diauth','mobile.integration')}


def save(**fields):
    with tempfile.NamedTemporaryFile(mode="w", dir=ROOT, delete=False) as f:
        json.dump(fields, f)
    os.replace(f.name, STATUS)


def state():
    saved = json.loads(STATUS.read_text()) if STATUS.exists() else {}
    return dict(saved, session_saved=(AUTH / "garmin_tokens.json").is_file())


def acquire():
    f = LOCK.open("a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    return f


def setup():
    """Called under the Garmin operation lock. Only a fully checked environment is reusable."""
    lockfile = HERE.with_name('garmin.lock')
    digest = hashlib.sha256(lockfile.read_bytes()).hexdigest()
    runtime = ROOT / 'environments' / (sysconfig.get_config_var('SOABI') + '-' + platform.machine() + '-' + digest)
    python = runtime / 'bin/python'
    ready = runtime / '.ready'
    if not (ready.is_file() and python.is_file()):
        subprocess.run([sys._base_executable, '-I', '-m', 'venv', '--clear', str(runtime)],
                       check=True, timeout=90, stdout=subprocess.DEVNULL)
        pip = [str(python), '-I', '-m', 'pip', '--isolated', '--disable-pip-version-check']
        subprocess.run([*pip, 'install', '--no-input', '--require-hashes', '--only-binary=:all:',
                        '--index-url', 'https://pypi.org/simple', '-r', str(lockfile)],
                       check=True, timeout=240, stdout=subprocess.DEVNULL)
        subprocess.run([*pip, 'check'], check=True, timeout=30, stdout=subprocess.DEVNULL)
        subprocess.run([str(python), '-I', '-c', 'from garminconnect import Garmin'], check=True)
        ready.touch()
    return python


def load_sdk():
    # Runner commands start with isolated Python and import the SDK only when using Garmin.
    runtime = setup().parent.parent
    scheme = sysconfig.get_paths(scheme='venv', vars={'base':str(runtime), 'platbase':str(runtime)})
    sys.path[:0] = list(dict.fromkeys([scheme['purelib'], scheme['platlib']]))
    return guarded_sdk()


def guarded_sdk():
    """The pinned SDK constructs login/MFA, token and API sessions through its client module."""
    import requests
    from garminconnect import Garmin, client

    class GarminCookies(requests.cookies.RequestsCookieJar):
        @property
        def jar(self):
            return self

    class GarminSession(requests.Session):
        def __init__(self):
            super().__init__()
            # The SDK's cookie-based login fallback uses the curl-compatible .jar accessor.
            self.cookies = GarminCookies()

        def send(self, request, **kwargs):
            url = urlsplit(request.url)
            if (url.scheme != 'https' or url.hostname not in GARMIN_HOSTS
                    or url.port not in (None, 443) or url.username is not None):
                raise CoachError('Unexpected Garmin connection destination')
            # Requests calls send on this same session for each redirect.
            return super().send(request, **kwargs)

    def post(url, **kwargs):
        with GarminSession() as session:
            return session.post(url, **kwargs)

    # Scope this adapter to garminconnect in the isolated plugin process.
    # The SDK's requests strategies support mobile login, MFA and ticket exchange.
    client.HAS_CFFI = False
    client.requests = SimpleNamespace(Session=GarminSession, post=post)
    return Garmin


def bind_profile(api):
    from personal import Plan
    import workspace_state
    path=ROOT.parent / 'personal' / 'runner.json'
    workspace_state.activate(path)
    Plan(path).bind(api)



LOGIN_TEXT = {
    'en': ('Unofficial Garmin integration. Credentials are sent from this Mac to Garmin. Enter your Garmin email.', 'Enter your Garmin password.', 'Enter the one-time code from Garmin.'),
    'zh-Hant': ('這是非官方 Garmin 整合。登入資料從這台 Mac 傳給 Garmin。請輸入 Garmin 帳號的電子郵件。', '請輸入 Garmin 密碼。', '請輸入 Garmin 的一次性驗證碼。'),
    'zh-Hans': ('这是非官方 Garmin 集成。登录信息将从这台 Mac 发送给 Garmin。请输入 Garmin 账户的电子邮箱。', '请输入 Garmin 密码。', '请输入 Garmin 的一次性验证码。'),
    'ja': ('Garmin 非公式の連携機能です。ログイン情報はこの Mac から Garmin に送信されます。Garmin のメールアドレスを入力してください。', 'Garmin のパスワードを入力してください。', 'Garmin のワンタイムコードを入力してください。'),
    'fr': ('Connexion non officielle à Garmin. Les identifiants sont envoyés de ce Mac à Garmin. Saisissez votre adresse e-mail Garmin.', 'Saisissez votre mot de passe Garmin.', 'Saisissez le code à usage unique de Garmin.'),
    'de': ('Inoffizielle Garmin-Anbindung. Ihre Zugangsdaten werden von diesem Mac an Garmin gesendet. Geben Sie Ihre Garmin-E-Mail-Adresse ein.', 'Geben Sie Ihr Garmin-Passwort ein.', 'Geben Sie den Einmalcode von Garmin ein.'),
    'es': ('Integración no oficial con Garmin. Este Mac envía tus credenciales a Garmin. Introduce tu correo electrónico de Garmin.', 'Introduce tu contraseña de Garmin.', 'Introduce el código de un solo uso de Garmin.'),
    'ko': ('Garmin 비공식 연동입니다. 로그인 정보는 이 Mac에서 Garmin으로 전송됩니다. Garmin 이메일 주소를 입력하세요.', 'Garmin 비밀번호를 입력하세요.', 'Garmin 일회용 인증 코드를 입력하세요.'),
}


def login_language():
    tag = os.environ.get('COACH_LOGIN_LANGUAGE', '').lower()
    if len(tag) > 64 or not re.fullmatch(r'[a-z]{2,8}(?:-[a-z0-9]{1,8})*', tag):
        return None
    language, *parts = tag.split('-')
    if language == 'zh':
        if 'hant' in parts or ('hans' not in parts and set(parts) & {'tw','hk','mo'}):
            return 'zh-Hant'
        if 'hans' in parts or set(parts) & {'cn','sg'}:
            return 'zh-Hans'
    return language if language in LOGIN_TEXT else None


class Cancelled(Exception):
    pass


def dialog(label, secret=False):
    language = login_language()
    if language is None:
        raise ValueError('Choose a supported login window language')
    text = LOGIN_TEXT[language][('email', 'password', 'mfa').index(label)]
    script = ('on run argv\nreturn text returned of (display dialog (item 1 of argv) '
              'with title "Coach Mew · Garmin Connect" default answer ""'
              + (' with hidden answer' if secret else '') + ')\nend run')
    p = subprocess.run(['/usr/bin/osascript','-e',script,'--',text],capture_output=True,timeout=300)
    if p.returncode:
        if b"-128" in p.stderr:
            raise Cancelled
        raise RuntimeError("dialog")
    return p.stdout.decode().removesuffix("\n")


def login():
    Garmin = guarded_sdk()
    email = dialog("email").strip()
    password = dialog("password", True)
    if not email or not password:
        raise Cancelled
    api = Garmin(email, password, prompt_mfa=lambda: dialog("mfa", True),
                 retry_attempts=1)
    with tempfile.TemporaryDirectory(dir=ROOT) as stage:
        api.login(stage)
        api.client.dump(stage)
        bind_profile(api)
        AUTH.mkdir(mode=0o700, exist_ok=True)
        os.replace(Path(stage) / "garmin_tokens.json", AUTH / "garmin_tokens.json")
    save(status="connected", message="Garmin 登入成功。可讀取最近一次跑步。")


def latest(api):
    rows = api.get_activities(start=0, limit=1, activitytype="running")
    now = datetime.now().astimezone().isoformat(timespec="seconds")
    if not isinstance(rows, list):
        raise ValueError("invalid activity response")
    if not rows:
        return dict(status="no_runs", checked_at=now)
    run = rows[0]
    start = datetime.fromisoformat(run["startTimeLocal"])
    meters, seconds = run["distance"], run["duration"]
    if any(type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in (meters, seconds)):
        raise ValueError("invalid run")
    return dict(status="ok", source="Garmin Connect", checked_at=now,
                start_local=start.isoformat(), distance_km=round(meters/1000, 3), duration_seconds=round(seconds))


def sdk_task(action):
    from garminconnect import GarminConnectAuthenticationError, GarminConnectTooManyRequestsError
    try:
        if action == "login":
            login()
        else:
            api = guarded_sdk()(retry_attempts=1)
            api.login(str(AUTH))
            bind_profile(api)
            result = latest(api)
            save(status="connected")
            return result
    except CoachError as err:
        save(status="blocked", message=str(err))
    except Cancelled:
        save(status="cancelled", message="跑者取消本次登入。")
    except GarminConnectTooManyRequestsError:
        save(status="rate_limited", message="Garmin 暫時限制連線，請稍後再試。")
    except GarminConnectAuthenticationError:
        save(status="authentication_required", message="Garmin 未接受這次登入，請在本機重新連接。")
    except Exception:
        save(status="login_failed" if action == "login" else "sync_failed",
             message="本次未成功，請檢查連線或本機登入視窗後再試。")
    return state()


def start_login(lock):
    save(status="preparing", message="正在準備 Garmin 連線元件，完成後會開啟本機登入視窗。")
    try:
        subprocess.Popen([sys.executable, "-I", str(HERE), "prepare"],
                         pass_fds=(lock.fileno(),), start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        save(status="launch_failed")
    return state()


def main(action):
    import platform_policy
    ticket = platform_policy.request(ROOT.parent / "personal", action, {})
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if action not in ("garmin_status","disconnect_garmin"):
        import workspace_state
        workspace_state.access(ROOT.parent/'personal',write=True)
    if action == "prepare":
        try:
            python = setup()
            save(status="signing_in", message="請在 Mac 登入視窗完成 Garmin 驗證。")
            # Exec keeps the operation lock across the login and MFA dialogs.
            os.execv(python, [str(python), "-I", str(HERE), "login"])
        except Exception:
            save(status="setup_failed", message="Garmin 元件準備失敗。請確認 Python 3.12–3.14 及 PyPI 網路連線，然後重試。")
        return {}
    if action in ("login", "fetch"):
        return sdk_task(action)
    lock = acquire()
    if lock is None:
        return dict(status="busy", operation=state().get("status"),
                    message="已有操作進行中，請完成 Mac 視窗操作，稍後再查詢。")
    with lock:
        platform_policy.recheck(ROOT.parent / "personal", action, {}, ticket)
        if action in ("connect_garmin","get_latest_garmin_run"):
            workspace_state.access(ROOT.parent/'personal',write=True)
            workspace_state.require_transition(ROOT.parent/'personal')
            import maintenance
            maintenance.require_writable(ROOT.parent/'personal')
        if action == "connect_garmin":
            if login_language() is None:
                return dict(status='choose_login_language', available=list(LOGIN_TEXT))
            return start_login(lock)
        if action == "disconnect_garmin":
            (AUTH / "garmin_tokens.json").unlink(missing_ok=True)
            save(status="disconnected")
            return state()
        if action == "garmin_status":
            status = state()
            if status.get("status") in ("preparing", "signing_in"):
                save(status="interrupted", message="上次登入程序中斷，可重新連接。")
            return {"status":"not_connected", **state()}
        if action != "get_latest_garmin_run":
            raise ValueError("unknown action")
        if not state()["session_saved"]:
            return dict(status="not_connected", message="請先使用 connect_garmin。")
        try:
            python = setup()
            p = subprocess.run([str(python), "-I", str(HERE), "fetch"],
                               capture_output=True, check=True, timeout=40)
            return json.loads(p.stdout)
        except (OSError, ValueError, subprocess.SubprocessError):
            save(status="sync_failed", message="讀取未完成，請稍後重試；若持續失敗請重新連接。")
            return state()


if __name__ == "__main__":
    os.umask(0o077)
    os.environ.pop("GARMINTOKENS", None)
    try:
        response = main(sys.argv[1])
    except CoachError as error:
        response = dict(status='blocked',message=str(error))
    except PermissionError:
        response = dict(status='local_error', message='This process cannot access Coach Mew storage. Check macOS or workspace permissions.')
    except (OSError,ValueError,subprocess.SubprocessError):
        response = dict(status='local_error',message='本機連線元件無法完成操作。')
    except Exception:
        response = dict(status='local_error',message='本機連線元件無法完成操作。')
        import support
        code = support.unexpected(ROOT.parent/'personal'/'runner.json', sys.argv[1])
        if code:
            response.update(invite_local_report=True, diagnostic_code=code)
    print(json.dumps(response))
