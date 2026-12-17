# KIWI record inventory

This inventory follows the logical files and the records that refer to
one another. A file census records presence. A comparison of byte spans
supports a layout. A guest check establishes behavior for one tested
profile and board. A row can have evidence at several of these levels. The
field rows behind these families, with offsets and evidence classes, are
in the [field inventory](field-inventory.md).

## Reference corpus

| Media sample | Files in the reachable tree | Runtime evidence |
| --- | --- | --- |
| NA VNS MMM DVD | 15 root files and 179 `IDX` files | CU-P28 cold boot, unchanged rebuild, same-size edit and two relocated display parcels |
| European MMM DVD | 15 root files and 67 `IDX` files | Read-only checks |
| MMM+ install pair | 6 root files on each image and 1,503 plus 1,269 `MAP` members. The manifest names 171 installed targets. | CU-P2006 fresh install, swap, reboot and road edit |

Both installation images were checked as a set. In this sample the detailed
road files and parcel index are on disc 1. Other targets span both discs.

## Record families

| Family | Containers and references | Current coverage and next evidence |
| --- | --- | --- |
| Optical filesystem | UDF directories and allocation extents, ISO 9660 and Joliet catalogs | Identifies all reference images. Verified [runtime file growth](mmm-dvd/na-vns.md#two-parcel-display-authoring) in final-sector padding across all three catalogs. `build-display-dvd --allocate-sectors` grows a map file past its last allocated sector, moves the files that own the sectors behind it to a new tail with the partition, the image and the backup anchor, and refuses anything it cannot prove. Field layouts: [optical metadata fields](mmm-dvd/optical-metadata.md). |
| Loader and map catalogs | `LOADING.KWI` names module families. `ALLDATA.KWI` and `ALLDATA.ME3` name logical files. | Header and management-table fields have read support. Determine which runtime paths use each catalog. |
| MMM+ installation | `P2006.SCE` orders `MAP` volumes by logical target. `DKLABEL.DAT` identifies the disc ordinal. | Compressed volume sizes and checksums verified. Test any additional copy flags as samples become available. |
| Spatial management | `PAR_MNG.ME` level, set, block and slot tables point into `0.1`, `0.2` and the parcel data files. | [Named slots](common/README.md#level-zero-parcel-index) and [bounded lookup](common/README.md#bounding-box-road-export) checked on both profiles. Coarser address spaces and additional split layouts remain open. Address units and the DVD read model: [parcel address word](mmm-dvd/parcel-address.md). The level record's [split dimensions](field-inventory.md#management-info-header-and-level-record) and the [split table](field-inventory.md#split-table) have field rows. |
| Main map distribution | Parcel headers describe the grid and address the road and other frames. | Selected road spans are bounded by the indexed basic size. [Parcel header rows](field-inventory.md#parcel-distribution-header), including the two-bit parcel kind, are in the field inventory. Inventory the remaining frame variants and the use of the full slot. |
| Road shapes and connection | Display classes contain chains, shape records and node references. | [Display chain edits](common/display-edits.md) gives what a writer can express in a chain and which pointers an insertion rebases. GeoJSON links and boundary rings checked against all three datasets. The same synthetic network rendered after a [factory MMM+ install](mmm-plus-hdd/display-map.md) and a [CU-P28 runtime cold boot](mmm-dvd/na-vns.md#two-parcel-display-authoring). Integrated coordinates have generated coverage. Supplementary road frames remain open for export. |
| Background and names | Parcel background and name frames hold additional display features. | Identify frame and record variants and verify which attributes control display at each scale. |
| Routing and restrictions | `REGION.KWI`, directed links, cost spans and IDs referenced from the road layer | [Core fields](common/routing.md) checked on [MMM+](mmm-plus-hdd/routing.md) and [NA VNS](mmm-dvd/routing.md); the [NA VNS frame codec](mmm-dvd/route-frame.md) re-encodes whole level-1 frames byte for byte and preserves opaque subframes. CU-P2006 routed over [generated links and took a forced detour](mmm-plus-hdd/routing.md#cu-p2006-route-choice). The [stock boundary trace](mmm-plus-hdd/routing.md#route-region-boundary-trace) resolves duplicate boundary coordinates and the explicit upper-link ordinals. One [appended connector](mmm-plus-hdd/routing.md#appended-connector-on-a-stock-region) keeps every stock ordinal and the ancestor correspondence; its pair and display join validate cleanly, while guest routing over it stays open. `build-osm-install` compiles one [OpenStreetMap file](mmm-plus-hdd/osm-input.md) into a replacement level-1 region and the two display parcels it covers, repairs the [boundary rows](mmm-plus-hdd/routing.md#boundary-rows-after-a-replacement) that pointed into the replaced region, writes a normal and a detour pair, and [reopens both](mmm-plus-hdd/routing.md#authoring-a-region-from-a-network) before publishing. The route-region writer reproduces the accepted two-parcel region byte for byte; a guest route over an OSM-built pair stays open. `validate-route-region --parcel` joins a parcel's chains to the region's costs. `read-route-frame` decodes the frame an image carries without the builder. Wide-ordinal references, the companion tables' payloads and the time and vehicle conditional records remain open. [Regulation selectors](common/regulations.md) states the row and its selector as far as the standard fixes them. A generated whole-area region needs [standard-cell bounds and grids](common/routing.md#how-cu-p2006-navi-reads-the-grid) and a level-2 parent; `add-route-upper-level` writes both ([generated region](mmm-plus-hdd/routing.md#a-generated-region-with-its-own-bounds)), and a 20 km CU-P2006 route across the test payload then calculates and draws. How Navi scales the non-square level-4 and level-6 grids, and a stock-like sparse level-2 network, remain open. |
| Search and POI | `INDEXDAT.KWI`, DVD `IDX` and installed search targets | File locations inventoried. Resolve trees, keys, targets, and their map references on each profile. |
| Guidance and auxiliary data | Guidance frames, parameters, traffic, voice and dictionaries | CU-P2006 builds guidance across parcels only through [boundary-node references](mmm-plus-hdd/parcels.md#boundary-nodes); with them a generated route runs the same guide-link passes as the stock route. The [guidance-bar street name](mmm-plus-hdd/greenfield-runtime.md#guidance-creation-across-parcel-edges) is still missing on generated data; the remaining differences against stock are intersection guidance records, node regulations, lane data and route-number shields. Inventory the other file and frame dependencies. Test which records can be empty and which the guest actively uses. |

References for the first spatial rows are KIWI Physical Storage Format
v1.22 sections 6.1-6.3 for parcel management, 7.1 for parcel distribution
and 7.2.2.1.1 for road chain, shape and connection fields. Media-specific
differences are recorded with their sample evidence in the profile pages.
