# KIWI map specification

The starting point is JIS D 0810:2004, the KIWI map storage standard.
This specification documents KIWI structures observed in Melco map media.
The current samples come from Volvo RTI MMM and MMM+.

| Section | Scope |
| --- | --- |
| [Common KIWI structures](common/README.md) | Disc bridge, binary fields, `ALLDATA` and `LOADING.KWI` |
| [Display chain edits](common/display-edits.md) | Link ID spans and pointer rebasing after a chain insertion |
| [Traffic regulation records and their selectors](common/regulations.md) | Restriction rows and their selector word, the condition table a code names, and what the standard leaves to metadata |
| [MMM runtime DVD](mmm-dvd/README.md) | Logical files on optical media, including [NA VNS](mmm-dvd/na-vns.md) |
| [Optical metadata fields](mmm-dvd/optical-metadata.md) | UDF file entries, partition descriptors, anchors, the integrity descriptor and the ISO 9660 and Joliet records of the DVD bridge |
| [Parcel address word](mmm-dvd/parcel-address.md) | `PAR_MNG.ME` address units and the parcel reads the CU-P28 traces show |
| [NA VNS route frame codec](mmm-dvd/route-frame.md) | The 46-word level-1 frame, what it computes and what it carries, and the extended region table |
| [NA VNS DVD routing](mmm-dvd/routing.md) | The extended region table, the narrow and wide header forms, and the read-only CU-P28 route across a display-parcel seam |
| [Guest cold-boot gates](mmm-dvd/guest-gates.md) | The two cold boots that close a generated routed fixture, and the MMM+ re-checks after a compiler or display change |
| [MMM+ HDD installation](mmm-plus-hdd/README.md) | Compressed install volumes, HDD file assembly and the [simple parcel records](mmm-plus-hdd/parcels.md) used by the demo |
| [MMM+ installed routing](mmm-plus-hdd/routing.md) | The installed region, the generated two-parcel fixture, an appended connector, the boundary trace and the boundary repair a replaced region needs |
| [Greenfield runtime on CU-P2006](mmm-plus-hdd/greenfield-runtime.md) | What a fully generated payload needs on the unit: startup, search, areas, street names, routing (standard-cell regions, level 2), guidance across parcel edges, and the stock-versus-generated differential method |
| [OpenStreetMap input](mmm-plus-hdd/osm-input.md) | The accepted elements and tags, every diagnostic, and what the install-pair command writes |
| [Two-parcel MMM+ display map](mmm-plus-hdd/display-map.md) | `build-display-map`, the generated parcel records, packaging and readback, and the CU-P2006 check |
| [Field inventory](field-inventory.md) | One row per field the writers touch, with its sentinel, consumer, support and evidence class |
| [Record inventory](inventory.md) | Coverage and open questions by record family and profile |
| [Routing records and display links](common/routing.md) | Region management, nodes, directed links, cost records and the display-seam join |

Both profiles appear on UDF 1.02 / ISO 9660 media that declare
`KIWI01-22-00`. Identify the profile from the disc's directory layout
and the module family names in `LOADING.KWI`. File extensions, volume
labels and software versions describe individual inputs.

A profile supplies access to logical files such as `0.1` and
`REGION.KWI` and resolves map references in the appropriate address
space. The common codec owns binary layouts demonstrated across profiles.
Each section describes the scope of its sample checks.
The same profile can identify multiple loader targets. The profile defines
the media layout, and the verification notes identify the hardware or
emulator used to test it. The emulator checks were made on
[melco-nav-emu](https://github.com/salakis/melco-nav-emu), which boots a
unit's own firmware and map data.
