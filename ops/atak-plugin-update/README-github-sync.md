# Push GitHub radio APKs onto the ATAK plugin update server

GPTAK already serves ATAK Package Management at:

```
https://takserver.gptakserver.net:8443/update
```

This folder now also watches GitHub and copies a new APK into that catalog whenever a release drops (or when you pin a tag).

## Two different programs, same radios

| GitHub repo | What it is | How ATAK sees it |
|---|---|---|
| [Ylianst/HTCommander](https://github.com/Ylianst/HTCommander) | Standalone radio-control app (daily releases). Controls UV-Pro / VGC Vero N-series over Bluetooth. | `app` — installable from ATAK Package Management, not loaded as an ATAK plugin |
| [atakmaps/TAK-UV-PRO](https://github.com/atakmaps/TAK-UV-PRO) | The actual ATAK plugin for those same radios (PLI / chat off-grid) | `plugin` — already on this server as UV-PRO 2.0.18; latest GitHub is 2.0.19 |

HTCommander is **not** an ATAK plugin. It still belongs on the update server so the van tablet can pull the APK from Package Management instead of sideloading a new GitHub build every day.

## TAKwerx plugins

Every takwerx repo that publishes an ATAK plugin APK is in `sources.json`. Each release ships three builds (ATAK-CIV 5.6, 5.7 and 5.8). The sync publishes all three and sets the plugin-api so ATAK only offers the build that matches the phone. An APK that is not signed by the TAK Product Center is skipped, because ATAK will not load it.

Not published, because they are not ATAK plugins: `atak-plugins` (the build workspace), `plss-data` (map packs the PLSS plugin downloads itself), `ATAK-Weather-Plugin` (no release), and the CloudTAK / installer repos.

The 4-hour cron picks up a newer takwerx release on its own. To push them now:

```bash
cd /home/dad/atak-plugin-update
./push.sh --source takwerx-market --source takwerx-map-depot --source takwerx-dozer-country --source takwerx-plss-grid --source takwerx-cam-depot --source takwerx-comms --source takwerx-fobs --source takwerx-evac-zone --source takwerx-traffic --source takwerx-feature-layer --source takwerx-atmosphere --source takwerx-cursorwerx --source takwerx-ipaws --source takwerx-signal-df
```

## Push a specific revision

```bash
cd /home/dad/atak-plugin-update

# See what GitHub has, write nothing
./push.sh --check

# Pin HTCommander to one release
./push.sh --source htcommander --tag v0.1.68

# Pin the UV-PRO ATAK plugin
./push.sh --source tak-uv-pro --tag v2.0.19

# Push whatever is newer than last time (both sources)
./push.sh
```

On the tablet: ATAK → Plugins / Package Management → Sync (`https://takserver.gptakserver.net:8443/update`). HTCommander shows up as a standalone app; UV-PRO as a plugin.

## Automatic checks

A user crontab runs `./push.sh` once a day at 04:15. State of the last pushed tag is in `state.json`. Add more GitHub APKs by editing `sources.json`.
