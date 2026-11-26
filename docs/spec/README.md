# KIWI map specification

The starting point is JIS D 0810:2004, the KIWI map storage standard.
This specification documents KIWI structures observed in Melco map media.
The current samples come from Volvo RTI MMM and MMM+.

| Section | Scope |
| --- | --- |
| [Common KIWI structures](common/README.md) | Disc bridge, binary fields, `ALLDATA` and `LOADING.KWI` |
| [MMM runtime DVD](mmm-dvd/README.md) | Logical files on optical media, including [NA VNS](mmm-dvd/na-vns.md) |
| [MMM+ HDD installation](mmm-plus-hdd/README.md) | Compressed install volumes, HDD file assembly and the [simple parcel records](mmm-plus-hdd/parcels.md) used by the demo |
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
