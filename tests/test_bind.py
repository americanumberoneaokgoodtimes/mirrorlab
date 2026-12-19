"""The server must not offer evidence to the network without a token."""

import pytest


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "::1"])
def test_loopback_needs_no_token(M, host):
    assert M.check_bind_security(host, None, False) is None


def test_remote_bind_with_a_token_is_fine(M):
    assert M.check_bind_security("0.0.0.0", "secret", False) is None


@pytest.mark.parametrize("host", ["0.0.0.0", "192.168.1.20", "::"])
def test_remote_bind_without_a_token_is_refused(M, host):
    with pytest.raises(SystemExit, match="Refusing to bind"):
        M.check_bind_security(host, None, False)


def test_remote_bind_without_a_token_needs_an_explicit_override(M):
    warning = M.check_bind_security("0.0.0.0", None, True)
    assert warning and "NO API token" in warning
