import sys

try:
    from keybox.cli import main
except ImportError as exc:  # a file Python needs is missing, or Windows refused to load it
    print(f"keybox: Key Box can't start: a part of Python didn't load ({exc}). Your keys are still in the box, "
          "locked and unchanged. Next: install Python from python.org, then run Key Box's "
          "install.ps1 again. Don't delete the KeyBox folder.", file=sys.stderr)
    sys.exit(1)

if __name__ == "__main__":
    sys.exit(main())
