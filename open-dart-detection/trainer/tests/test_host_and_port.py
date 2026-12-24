"""Host headers used to build a LAN URL keep an IPv6 literal's brackets."""
from trainer.json_body import host_and_port


def test_an_ipv6_host_keeps_its_brackets_and_port():
    assert host_and_port("[fd00::1]:8788", "8788") == ("[fd00::1]", "8788")
    assert host_and_port("[fd00::1]", "8788") == ("[fd00::1]", "8788")
    assert host_and_port("192.168.0.10:8788", "9") == ("192.168.0.10", "8788")
