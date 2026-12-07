FROM alpine:3.20
# iputils ping gives "-M do" (set DF) for the MTU tests.
# iperf (v2) sends and joins multicast groups and marks DSCP for the QoS tests.
RUN apk add --no-cache iputils iproute2 tcpdump iperf
