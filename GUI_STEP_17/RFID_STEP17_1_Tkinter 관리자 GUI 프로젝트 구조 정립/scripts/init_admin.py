"""One-time local administrator setup. Does not accept passwords on the command line."""
import argparse
import getpass
import sys
import warnings

from app.models.auth import AuthError, PasswordPolicyError, AuthUnavailable
from app.services.auth_service import AuthService


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, help="Existing SQLite database")
    parser.add_argument("--branch-code", help="Required when more than one branch exists")
    args = parser.parse_args(argv)
    try:
        auth = AuthService(args.db, args.branch_code)
        auth.check_initializable()
        if not sys.stdin.isatty():
            raise AuthUnavailable("비밀번호 설정은 대화형 콘솔에서만 실행하세요.")
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            first = getpass.getpass("New administrator password (15-128 characters): ")
            second = getpass.getpass("Confirm administrator password: ")
        if first != second:
            raise PasswordPolicyError("비밀번호 확인이 일치하지 않습니다.")
        auth.initialize(first)
    except (AuthError, EOFError, KeyboardInterrupt, getpass.GetPassWarning) as exc:
        print(str(exc) if isinstance(exc, AuthError) else "Administrator setup cancelled.", file=sys.stderr)
        return 1
    print("Administrator initialized. No password was printed. Start admin_gui.py to log in.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
