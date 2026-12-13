"""Invitation-only edition. It never opens the local app's database or LAN port."""

import os
import sys
from pathlib import Path


def main():
    # No .env or database credentials are needed by this edition.
    os.environ["PYTHON_DOTENV_DISABLED"] = "1"
    from frontend.interface.login_interface import LoginInterface

    data = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "Telegraph" / "Internet"
    if "--check-internet" in sys.argv:
        # Exercise the public handshake without using the user's room or keys.
        from tempfile import TemporaryDirectory

        from backend.internet import InternetHost

        with TemporaryDirectory() as temporary:
            host = InternetHost(Path(temporary), cache=data)
            try:
                host.start()
            except Exception as exc:
                # Don't include URLs, invite secrets, credentials or request contents.
                details = [host.stage]
                while exc is not None and len(details) < 8:
                    status = getattr(getattr(exc, "response", None), "status_code", "")
                    details.append(f"{type(exc).__name__} {status} {getattr(exc, 'errno', '')}")
                    exc = exc.__cause__ or exc.__context__
                data.mkdir(parents=True, exist_ok=True)
                (data / "connection-check.txt").write_text("\n".join(details), encoding="utf-8")
                return 1
            finally:
                host.close()
        (data / "connection-check.txt").write_text("OK", encoding="utf-8")
        return 0
    app = LoginInterface(internet_dir=data)
    if "--smoke-test" in sys.argv:
        app.root.withdraw()
        app.toggle_language()
        app.root.update()
        app.close()
        return
    try:
        app.root.mainloop()
    finally:
        if app.host:
            app.host.close()


if __name__ == "__main__":
    sys.exit(main())
