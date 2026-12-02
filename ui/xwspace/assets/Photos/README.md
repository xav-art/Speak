# Photos

NASA photographs, resized for the web (progressive JPEG, quality 82, metadata removed). NASA does not copyright most of its images, so you can use them with a credit line. Read the rules in the brand book (Imagery) before you add a photo.

- Show each photo with its credit line in `caption` style, directly under the photo or on the page that uses it.
- Do not use the NASA insignia or logotype, and do not suggest that NASA endorses the work.
- Before you add a new photo, read its credit line. If it names ESA, CSA, STScI, DLR, or a named photographer, or shows a licence such as CC BY-NC-ND, do not use it until you check the terms.

| File | Size | Use | Credit line | Source |
| --- | --- | --- | --- | --- |
| `earthset-artemis-ii.jpg` | 2400 x 1600 | Hero, Banner (position 50% 50%) | Image: NASA, Artemis II | NASA Image Library `art002e021278`, "A Breathtaking Earthset from Orion", 6 Apr 2026 |
| `full-moon-apollo-11.jpg` | 1194 x 1200 | Project card, Moon detail panel | Image: NASA, Apollo 11 | NASA Image Library `as11-44-6667`, full Moon from Apollo 11, 21 Jul 1969 |
| `saturn-day-the-earth-smiled.jpg` | 1800 x 700 | Project card, Banner (position 0% 50%) | Image: NASA/JPL-Caltech/SSI | NASA Image Library `PIA17172`, "The Day the Earth Smiled", Cassini, 2013 |
| `phytoplankton-barents-sea.jpg` | 1400 x 1011 | Project card, Banner (position 50% 50%) | Image: NASA Earth Observatory | NASA Image Library `GSFC_20171208_Archive_e001985`, phytoplankton bloom in the Barents Sea, 31 Aug 2010 |
| `mars-viking-globe.jpg` | 1200 x 1200 | Mars detail panel | Image: NASA/JPL/USGS, Viking | NASA Image Library `PIA00407`, "Global Color Views of Mars" |
| `moon-disc.jpg` | 800 x 800 | Orbit disc | Image: NASA, Apollo 11 | Square crop of `full-moon-apollo-11.jpg`: the Moon touches all four edges |
| `mars-disc.jpg` | 800 x 800 | Orbit disc | Image: NASA/JPL/USGS, Viking | Copy of `mars-viking-globe.jpg` at 800 px: Mars touches all four edges |

`Banner` marks the photos that `report_starter.py` can pick at random, with the crop position. `Orbit disc` marks the bodies that `DataOrbit` can pick at random. Draw a disc inside a circle clip: its centre is the image centre, and its radius is half the image width.

The full-size originals are in the `downloads` folder beside `project`, on the computer that built this system. They are not published.
