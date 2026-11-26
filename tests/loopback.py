"""Test only: lets the worker post to the local stand-in server.

The worker's own validate_url accepts nothing but https Discord / Slack
URLs, and it has no switch to loosen that. The tests replace two of its
functions in their own process (or, for a run through the SDK's fake host,
in the wrapper loopback_worker.py, which is not part of the plugin):

- validate_url: also accepts http://127.0.0.1:<port>/... (a path under
  /services/ is Slack, any other Discord), else the real check
- build_opener: no proxy (a proxy of the test machine must not take the
  loopback request)
"""

import urllib.parse
import urllib.request

import worker

_real_validate = worker.validate_url


def loopback_validate(url):
    split = urllib.parse.urlsplit(url.strip()) if isinstance(url, str) else None
    if split is not None and split.scheme == "http" and split.hostname == "127.0.0.1":
        service = "slack" if split.path.startswith("/services/") else "discord"
        return worker.Target(service, url.strip())
    return _real_validate(url)


def loopback_opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), worker._NoRedirect())


def install():
    worker.validate_url = loopback_validate
    worker.build_opener = loopback_opener
