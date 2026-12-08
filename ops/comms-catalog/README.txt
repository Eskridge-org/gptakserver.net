GPTAK Comms catalog
====================

The Oregon ham and GMRS repeater list for the takwerx Comms plugin.

Source file:
  /home/dad/Downloads/local.json

Published at:
  https://takserver.gptakserver.net/comms/catalog.json

ATAK devices get the address from device profiles GPTAK-Comms-Catalog
(on enrollment) and GPTAK-Comms-Catalog-OnConnect (on every connection).
The preference key is comms_base_url. Comms then downloads catalog.json
from that address once a day, and again when someone taps Sync catalog.

A phone that already has atak/tools/comms/local.json keeps that file and
does not download this one. Delete local.json on that phone, force-stop
ATAK, connect once, then open Comms and tap Sync catalog.

In Comms, set State to OR. Within 50 miles hides Roseburg.

After editing local.json, republish the file the phones download:

  /home/dad/comms-catalog/publish.sh

The preference does not need to be uploaded again unless the address changes.
To upload it again:

  python3 /home/dad/comms-catalog/build_package.py
  docker cp /home/dad/comms-catalog tak-portal:/tmp/comms-catalog-upload
  docker exec tak-portal node /tmp/comms-catalog-upload/upload_to_tak.js
