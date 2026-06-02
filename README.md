# mc-console-stream

A live, public, read-only web view of your Minecraft server console.

```
PebbleHost ──SFTP tail──> relay (this) ──> Cloudflare Tunnel ──> public HTTPS ──> browsers (SSE)
            logs/latest.log   strips IPs        no port-forward
```

The relay tails `logs/latest.log` over SFTP, strips IP addresses from every
line, and streams the rest to browsers over Server-Sent Events. It binds to
`localhost` only: the internet reaches it through a Cloudflare Tunnel, so you
never open a port on your home router and your home IP stays hidden.
