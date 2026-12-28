# rds2ntp

Set a computer's clock, and serve time to a network, from the clock time that FM
radio stations broadcast over RDS. Intended as an offline fallback for internet
time servers.

```
RTL-SDR dongle -> rtl_fm -> redsea -> rds2ntp.py -> shared memory -> chrony
```

Stations send the time in RDS group 4A, once a minute. In testing, a good station
stayed within roughly 50-100 ms once the reception delay was corrected for.

RDS is not authenticated: anyone transmitting on the frequency can send a false
time. Don't rely on it for anything security-critical.

## Status

Early version, tested on one computer (Ubuntu 24.04, chrony 4.5, RTL2838 / R820T
dongle, redsea 1.3.1) with one station.

Tested:

- Receiving and decoding clock time from a live station, and rejecting false times
- chrony reading the samples and measuring their offset, in sessions of up to about
  an hour
- Setting up the Python environment and building redsea in a clean folder
- Freeze detection, using a simulated radio

Not confirmed yet:

- Recovery after a real sleep and wake with the dongle connected
- Running as a systemd service, and the installation steps that need `sudo`, on a
  fresh computer
- chrony switching to RDS when the internet is unavailable, including the `poll 6`
  setting
- Serving time to other computers on the network
- Use with `ntpd`, which reads the same shared memory format
- Long-term stability of the reception delay

## You need

- An RTL-SDR dongle (tested with an RTL2838 / R820T) and an FM antenna
- Linux with systemd (tested on Ubuntu 24.04)
- A station that broadcasts RDS clock time; not all do

## Getting started

### 1. Install packages

Installing chrony normally replaces `systemd-timesyncd`. Don't run `ntpd` as well.

```
sudo apt install rtl-sdr chrony python3-venv git build-essential meson libsndfile1-dev libliquid-dev
```

To use the dongle without root, your user must be in the `plugdev` group (log out
and in again afterwards):

```
sudo usermod -aG plugdev $USER
```

### 2. Set up the project folder

Run this in the project folder. The Python environment can't be copied between
computers, so create it on each one. Do **not** add `--clear`: it would delete the
project's files.

```
python3 -m venv .
bin/pip install -r requirements.txt
```

### 3. Build redsea

This puts [redsea](https://github.com/windytan/redsea) 1.3.1 in the project's `bin`
folder. Without it, the launcher uses the `redsea` on your PATH.

```
git clone --depth 1 --branch v1.3.1 https://github.com/windytan/redsea.git /tmp/redsea-src
meson setup --buildtype=release /tmp/redsea-src/build /tmp/redsea-src
meson compile -C /tmp/redsea-src/build
install -m755 /tmp/redsea-src/build/redsea bin/redsea
```

### 4. Check reception

Replace 99.8 with your station's frequency in MHz:

```
./rds2ntp.sh 99.8 --dry-run --debug
```

- About 11 groups/s is a full signal. If it's much lower, move the antenna, or try
  another gain by changing `-g 40` in `rds2ntp.sh`.
- A `4A group` line should appear just after each full minute. If none has appeared
  after 5 minutes with a good signal, try another station.
- The first time is always `skipped`: a second one has to confirm it.

Stop it with Ctrl+C.

### 5. Set up chrony

`chrony-rds.conf` only measures RDS at first (`noselect`). It also lets
`192.168.0.0/16` query this computer for time: change or remove the `allow` line to
suit your network.

```
sudo cp chrony-rds.conf /etc/chrony/conf.d/rds.conf
echo 'log refclocks statistics tracking' | sudo tee /etc/chrony/conf.d/log.conf
sudo systemctl restart chrony
```

### 6. Install the service

This fills in your username and the folder's path. Run it as your normal user, in
the project folder. First edit the frequency in `rds2ntp.service.in` if it isn't 99.8.

```
sed "s#@USER@#$USER#; s#@DIR@#$PWD#" rds2ntp.service.in | sudo tee /etc/systemd/system/rds2ntp.service
sudo systemctl daemon-reload
sudo systemctl enable --now rds2ntp
journalctl -u rds2ntp -f
```

From the second clock time onwards you should see `sent: ok`. If you move the
folder, repeat this step.

### 7. Calibrate the delay

Radio buffering makes the time arrive late, by about 0.58 s on the first test
computer. Expect a different value on other hardware or stations.

While the computer is synced to internet servers, let the service run for an hour,
then look at `system-rds` in the log:

```
journalctl -u rds2ntp --since -1h | grep 'sent: ok'
```

It should average close to zero. If it doesn't, **add** the average to the `--delay`
value in `/etc/systemd/system/rds2ntp.service`. For example, with `--delay 0.58` and
an average of `+0.040s`, use `--delay 0.62`. Then:

```
sudo systemctl daemon-reload
sudo systemctl restart rds2ntp
```

### 8. Let chrony use RDS

Once the offset is steady, change the `refclock` line in
`/etc/chrony/conf.d/rds.conf` to:

```
refclock SHM 2 refid RDS poll 6 precision 1e-1 delay 0.5 stratum 10
```

```
sudo systemctl restart chrony
```

- Without `noselect`, chrony can set the clock from RDS. It should still prefer
  internet servers while they are reachable.
- `stratum 10` tells clients that this is a low-quality source.
- `poll 6` should make RDS usable within about 5 minutes, instead of about 13 with
  `poll 8`, but with noisier readings.

## Checking it

```
chronyc sources
chronyc sourcestats
```

On the `RDS` line, `Reach` should climb to 377. `#?` means it isn't usable (yet), or
that `noselect` is set.

For graphs of the last 24 hours, week and month (`sudo apt install gnuplot-nox`):

```
./plot-rds.sh           # or: ./plot-rds.sh 24h | 1week | 1month
```

Chrony's logs are kept for about 4 weeks by default. For a full month, add
`rotate 5` inside the braces in `/etc/logrotate.d/chrony`.

## Sleep and freezes

`rtl_fm` can freeze when the computer sleeps. If no RDS data arrives for 30 seconds,
the feed exits and systemd restarts it 15 seconds later. In a terminal it only
exits. Change the limit with `--stall-timeout SECONDS` (0 turns it off).

To test it, put the computer to sleep for a minute and wake it. If the radio froze,
the log shows `No RDS data for 30s`, then a restart, and `sent: ok` a few minutes
later. If it keeps restarting without data, unplug the dongle and plug it back in.

A computer that sleeps can't serve time to others, so turn off automatic sleep if
other devices depend on it.

## Troubleshooting

| Problem | Try |
|---|---|
| `Radio stream ended` | Is the dongle plugged in, and not used by another program or the service? Add `--debug` to see `rtl_fm`'s messages |
| `usb_claim_interface error` | Something else has the dongle: `sudo systemctl stop rds2ntp` before running it by hand |
| No 4A groups | Improve the signal or try another station |
| `disagrees with previous sample` | Occasional ones are decoding errors and are ignored |
| `RDS` empty in `chronyc sources` | Is the feed running and logging `sent: ok`? |

## Files

| File | Purpose |
|---|---|
| `rds2ntp.sh` | Launcher: radio, decoder and feed |
| `rds2ntp.py` | Checks the clock times and passes them to chrony (`--help` for options) |
| `rds2ntp.service.in` | systemd service template |
| `chrony-rds.conf` | Example chrony configuration |
| `plot-rds.sh` | Offset graphs |
