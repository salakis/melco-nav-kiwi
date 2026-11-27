# Guest cold-boot gates

Record map rendering and route selection as separate checks. Retain
enough information to replay each check with the same media, firmware,
seed, waypoints and route preferences. Keep media, route data and
captures out of the public checkout.

## MMM runtime DVD

1. Inspect the finished DVD and re-export the authored parcels. Check
   the indexed seam and the intended connections.
2. Cold-boot CU-P28 and check that the guest draws the authored roads.
3. For a routing test, confirm the start and destination are on the
   intended roads. Record the selected road sequence or a guidance
   overlay that distinguishes the expected route from every alternate.
   The displayed distance is a secondary check.
4. For a detour test, repeat from the same guest seed and waypoints.
   Require the alternate roads in guidance and confirm that the closed
   arm is absent from the selected route.

A stock CU-P28 route changed after a display-chain edit. Guest
acceptance for a generated DVD route remains open. The
[route frame reader](route-frame.md#reading-it-back) walks recorded
adjacency and access bits within one region.

## MMM+ installation

1. Reopen both discs and check the decompressed logical map files.
2. Install on a fresh CU-P2006 HDD, swap discs as prompted, and verify
   that activation places the installed files in the map directory.
3. Cold-boot and check the authored map and selected roads. Run the
   normal and detour variants independently from a fresh installation.

See the
[generated MMM+ fixture](../mmm-plus-hdd/routing.md#generated-two-parcel-fixture)
for the verified route and its scope.
