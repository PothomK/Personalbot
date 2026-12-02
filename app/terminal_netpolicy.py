"""Fixed program for the trusted network-setup sidecar, inside a task netns only."""
import ipaddress
import os
import socket
import struct
import sys


def apply():
    # RTM_NEWRULE, FIB_RULE_HDR, FRA_DST, FRA_PRIORITY (linux/fib_rules.h).
    # Prohibit before "main" routing, including directly connected private subnets.
    networks = ["0.0.0.0/8","10.0.0.0/8","100.64.0.0/10","127.0.0.0/8","169.254.0.0/16",
                "172.16.0.0/12","192.0.0.0/24","192.0.2.0/24","192.88.99.0/24","192.168.0.0/16",
                "198.18.0.0/15","198.51.100.0/24","203.0.113.0/24","224.0.0.0/4","240.0.0.0/4","::/0"]
    for arg in sys.argv[1:]:
        ip = ipaddress.ip_address(arg)
        if ip.version==4 and not any(ip in ipaddress.ip_network(cidr) for cidr in networks[:-1]):
            networks.append(str(ip)+"/32")

    def attr(kind,data):
        raw=struct.pack("=HH",4+len(data),kind)+data
        return raw+b"\0"*(-len(raw)%4)

    with socket.socket(socket.AF_NETLINK,socket.SOCK_RAW,socket.NETLINK_ROUTE) as nl:
        nl.bind((0,0))
        nl.settimeout(3)
        for seq,cidr in enumerate(dict.fromkeys(networks),1):
            net=ipaddress.ip_network(cidr)
            family=socket.AF_INET6 if net.version==6 else socket.AF_INET
            hdr=struct.pack("=BBBBBBBBI",family,net.prefixlen,0,0,0,0,0,8,0)  # FR_ACT_PROHIBIT
            dst=attr(1,net.network_address.packed) if net.prefixlen else b""
            rule=hdr+dst+attr(6,struct.pack("=I",1000+seq))
            msg=struct.pack("=IHHII",len(rule)+16,32,0x605,seq,0)+rule
            nl.sendto(msg,(0,0))
            reply=nl.recv(65536)
            _,kind,_,reply_seq,_=struct.unpack_from("=IHHII",reply)
            if kind!=2 or reply_seq!=seq:
                raise RuntimeError("network policy acknowledgment missing")
            status=struct.unpack_from("=i",reply,16)[0]
            if status:
                raise OSError(-status,os.strerror(-status))
    # The per-namespace local routing table continues to serve guest loopback.
    # Resolving a prohibited private destination must fail in the kernel.
    with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.168.65.254",443))
        except PermissionError:
            return
        raise RuntimeError("private route remained available")


if __name__=="__main__":
    apply()
