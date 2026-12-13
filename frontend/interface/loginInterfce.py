"""Compatibility entry point for older launchers."""

if __package__:
    from .login_interface import LoginInterface
else:
    from login_interface import LoginInterface

__all__ = ["LoginInterface"]

if __name__ == "__main__":
    LoginInterface().root.mainloop()
