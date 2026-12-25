"""One list that permits what two lists both permit: no host more, and none less."""

import itertools

from plimsoll_contracts.targets import matches_allowlist, within

ENTRIES = [
    "example.com",
    ".example.com",
    ".api.example.com",
    "v1.api.example.com",
    "notexample.com",
    ".other.org",
    "10.0.0.0/8",
    "10.20.0.0/16",
    "10.20.30.40/32",
    "10.20.30.40",
    "2001:db8::/32",
    "2001:db8::7",
]
HOSTS = [
    "example.com",
    "www.example.com",
    "api.example.com",
    "v1.api.example.com",
    "notexample.com",
    "x.other.org",
    "10.1.1.1",
    "10.20.1.1",
    "10.20.30.40",
    "2001:db8::7",
    "2001:db9::7",
    "localhost",
]


def test_it_permits_exactly_what_both_do() -> None:
    lists = [list(pair) for pair in itertools.combinations_with_replacement(ENTRIES, 2)]
    for one, other in itertools.product(lists, repeat=2):
        both = within(one, other)
        for host in HOSTS:
            expected = matches_allowlist(host, one) and matches_allowlist(host, other)
            assert matches_allowlist(host, both) == expected, (one, other, both, host)


def test_nothing_on_either_side_is_nothing() -> None:
    assert within([], ["example.com"]) == []
    assert within(["example.com"], []) == []
