import sys

# ``python -m`` prepends the working directory, which is usually the repository
# under review. Drop it before anything else is imported from there.
if not sys.flags.safe_path and sys.path:
    del sys.path[0]

from assertguard.cli import entry  # noqa: E402

if __name__ == "__main__":
    entry()
