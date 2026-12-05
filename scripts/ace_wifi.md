# RDK X5 连 Ace Pro 2 热点

在 **RDK X5** 上操作。Mac 继续用网线连板子。先开相机热点，从相机上看热点名和密码。下面需要 `sudo` 的命令由队长在板子上执行。

## 1. 先看网线和 Wi-Fi

```sh
nmcli -f DEVICE,TYPE,STATE,CONNECTION device status
ip -br address
ip route get 192.168.42.1
MAC_IP='填 Mac 的网线 IP'
ip route get "$MAC_IP"
ip -4 route show default
ip -6 route show default
```

把 `MAC_IP` 换成实际地址。记下走 Mac 的 `dev` 网口。相机地址现在可能查不到，也可能被送到原来的默认网口。Wi-Fi 设备应出现在 `nmcli` 里，状态不能是 `unmanaged`。如果找不到或显示 `unmanaged`，先停在这一步，让队长确认谁在管 Wi-Fi。

## 2. 手动连一次

将下面的网卡名和热点名换成自己的。只创建一次。输密码时跟着终端提示走。

```sh
WIFI='wlan0'
SSID='换成相机热点名'
sudo nmcli connection add type wifi ifname "$WIFI" con-name ace-camera ssid "$SSID" \
  wifi-sec.key-mgmt wpa-psk connection.autoconnect no \
  ipv4.method auto ipv4.never-default yes ipv4.ignore-auto-dns yes \
  ipv6.method auto ipv6.never-default yes ipv6.ignore-auto-dns yes \
  802-11-wireless.powersave 2
sudo nmcli --ask --wait 25 connection up ace-camera
```

把第 1 步的检查再做一次。相机地址现在应走 Wi-Fi，Mac 地址仍走原来的网口。两条默认路由都不应指向相机热点。这里已禁止使用热点给的 DNS，也关闭了 Wi-Fi 省电。

## 3. 测完手动断

```sh
sudo nmcli --wait 15 connection down ace-camera
```

确认手动连和断都没问题，再用 `sudo nmcli connection modify ace-camera connection.autoconnect yes` 开启开机自动连。

板上机械臂服务监听 `0.0.0.0:8000` 时，Wi-Fi 侧也可能访问。用 `ss -ltn 'sport = :8000'` 检查监听地址，用 `ip -4 address show dev "$WIFI"` 看板子的 Wi-Fi 地址。探路时只用自己的相机热点。

两块 RDK 的出厂网线 IP 都是 `192.168.127.10`。一台 Mac 同时接两块前，先让队长把它们改成不同地址。
