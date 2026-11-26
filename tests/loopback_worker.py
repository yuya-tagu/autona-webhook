"""Test only: worker.py with the loopback patch (tests/loopback.py), as the
entry of a dev copy the fake-host tests make. Not shipped."""

import autona_plugin as ap
import loopback
import worker

if __name__ == "__main__":
    loopback.install()
    ap.main(worker.JOBS)
