"""Stop a single Personalbot-owned VM if its host process loses the lease pipe."""
import subprocess
import sys
import uuid

if __name__ == "__main__":
    # pythonw has no sys.stdin when its standard handle is absent. The parent
    # always provides a pipe, and normal shutdown explicitly releases us.
    if sys.stdin.buffer.read(1) != b"1":
        subprocess.run([sys.argv[1], "stop", "--id", str(uuid.UUID(sys.argv[2]))],
                       timeout=90, creationflags=subprocess.CREATE_NO_WINDOW)
