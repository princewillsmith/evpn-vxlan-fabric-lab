FROM alpine:3.20
# iputils ping gives "-M do" (set DF) for the MTU tests
RUN apk add --no-cache iputils iproute2 tcpdump
