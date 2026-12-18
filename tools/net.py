#!/usr/bin/env python3
"""
Try a network operation again when it fails for a moment.

  net.retry(fn, *args)    Call fn(*args). On a network failure wait and call it again,
                          up to four tries. The last failure is raised.
"""

import http.client, subprocess, time
from urllib.error import HTTPError

DELAYS = (5, 15, 30)    # Seconds to wait before the 2nd, 3rd and 4th try

def transient(e):
    """True for a failure worth another try. A refusal such as 404 is not."""
    if isinstance(e, HTTPError): return e.code in (408, 429) or e.code >= 500
    return isinstance(e, (OSError, http.client.HTTPException, subprocess.CalledProcessError))

def retry(fn, *args, **kwargs):
    for delay in (*DELAYS, None):
        try:
            return fn(*args, **kwargs)
        except Exception as e:
            if delay is None or not transient(e): raise
            time.sleep(delay)
