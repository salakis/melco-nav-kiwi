# North American VNS

The North American DVD sample uses the [MMM runtime DVD profile](README.md).
Its loader catalog lists both CU-P28 and CU-P2001E module families.

The sampled disc includes `ALLDATA.KWI` and `ALLDATA.ME3`. Each declares
KIWI 1.22 and uses the [common catalog layout](../common/README.md).
The two catalogs carry distinct data versions and management records.
The disc also contains `STARTUP.ME3`. Treat the catalogs as separate
inputs. Which one the guest selects remains open.

The sampled route frames use a 46-word header for the checked table
layout. The [ordinary shape codec](../common/README.md#ordinary-road-shape-interpolation)
can edit the checked subset of road interpolation records in place.

## Runtime DVD check

CU-P28 rendered the original disc and a rebuilt UDF 1.02, ISO 9660 and
Joliet bridge with byte-identical file payloads. The rebuild relocated
the root and `IDX` directories, ISO path tables and both catalogs while
retaining the original map extents. All three filesystem views agreed on
the layout. The rebuilt image produced the same map pixels as the original.

The guest rejected a rebuild whose ISO root directory was placed above
the 4 GiB byte boundary. The drive trace shows the request at the root
address modulo 4 GiB. The successful rebuild placed its directory metadata
below the boundary. Some map reads from the original disc reach beyond
4 GiB, so this observation concerns the tested directory lookup path.

A same-size edit of one named level-zero parcel changed one interpolation
byte. The guest read the edited range and displayed the bend. This check
used CU-P28. CU-P2001E guest acceptance remains open.
