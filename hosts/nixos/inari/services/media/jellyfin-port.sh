# jellyfin-port NETWORK-XML PORT
# Jellyfin listens on its default 8096 until network.xml names another port,
# and writes that file only during its first start. Without one, a fresh
# install would serve 8096 while nginx, Gatus and Pangolin expect PORT, so
# this writes a file with just the port; Jellyfin fills in the rest from its
# defaults and keeps the value. An existing file keeps everything else.
xml=$1 port=$2
if [[ ! -e $xml ]]; then
	cat >"$xml.tmp" <<EOF
<?xml version="1.0" encoding="utf-8"?>
<NetworkConfiguration xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xsd="http://www.w3.org/2001/XMLSchema">
  <InternalHttpPort>$port</InternalHttpPort>
</NetworkConfiguration>
EOF
	mv "$xml.tmp" "$xml"
elif grep -q '<InternalHttpPort>' "$xml"; then
	sed -i "s|<InternalHttpPort>[0-9]*</InternalHttpPort>|<InternalHttpPort>$port</InternalHttpPort>|" "$xml"
else
	sed -i "s|</NetworkConfiguration>|  <InternalHttpPort>$port</InternalHttpPort>\n</NetworkConfiguration>|" "$xml"
fi
