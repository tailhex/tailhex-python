"""``python -m tailhex``: the same as the ``tailhex`` command, whatever else is called
``tailhex`` on this machine's PATH."""

from .cli import run

if __name__ == "__main__":
    run()
