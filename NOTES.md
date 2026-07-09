# Sony AVF_INFO Reverse Engineering Notes

Working scope: Sony still-image index files under `AVF_INFO`.

## Proven Files

- `AVF_INFO/AVIN0001.BNP`
- `AVF_INFO/AVIN0001.INP`
- `AVF_INFO/AVIN0001.INT`

`PRV00001.BIN` appears to be a preview/cache file. It can disappear after `Recover Image DB`.

## Image Records

- Image records are 128 bytes.
- Image path starts at record offset `0x45`.
- Path strings are fixed Sony-style relative paths, for example:
  - `17960622/DSC09998.JPG`
  - `17960622/DSC09998.ARW`
- Record base is `path_offset - 0x45`.
- Valid image record bases observed are 128-byte aligned.

Known fields:

| Offset | Meaning |
| --- | --- |
| `0x00` | active flag: `0x01` active, `0x00` deleted/inactive |
| `0x1a..0x1b` | image leaf/group ID, not unique per image |
| `0x28..0x2f` | file size encoded as `file_size << 16` |
| `0x30..0x33` | type: `1` JPG; ARW observed as `4` in incremental DBs and `2` after full regeneration |
| `0x38..0x3b` | image object ID |
| `0x45` | path string |
| `0x64..0x67` | pair/link tag, e.g. `000a0104` JPG, `000a0105` ARW |
| `0x68..0x6b` | pair/helper link ID |

## Index/Helper Records

- Top still index records have tag `000c0127` at record offset `0x28`.
- Top still index count is at offset `0x30`.
- JPEG and ARW top index records moved after full `AVF_INFO` regeneration, so the tool discovers them by structure/count instead of hard-coding offsets.
- Index/helper list entries are 16-bit IDs followed by `0000`.
- List trailer is `000000080122fe5c`; the first two trailer bytes overlap the padding of the last list entry.
- Tail image group ID is the last list entry before the trailer.
- The tail group helper record has ID `group_id + 1`.
- Root next object ID is at file offset `0x34`.
- Root max node ID is at file offset `0x80 + 0x40`.
- Allocation bitmap record has ID `0x009a`; node bits are set MSB-first.
- Sony-style PC-imported JPG uses a five-record block:
  - helper record with ID `group_id + 1`
  - type-2 record with ID `group_id + 2`
  - type-2 record with ID `group_id + 3`
  - type-2 sentinel with no ID
  - image record using `group_id`
- The new `group_id` is appended to the top JPEG index list.
- The helper record points at `group_id + 4`; that ID is allocated in the bitmap/root max-node field but does not appear as a record ID.

Unknown fields still under investigation:

- auxiliary record meanings
- folder/date/playback index records
- BNP vs INP role after full regeneration

Timestamp update after 2026-06-23 RAW+JPG replay:

- Sony timestamp values are seconds since `1972-01-01`, stored big-endian.
- Image record `0x3c`/`0x40` are local capture time, with seconds floored to an even value.
- Image/helper record `0x1e`/`0x22` use the camera's adjusted time offset. On this card the inferred offset is `+25200` seconds.
- RAW+JPG helper records use adjusted capture time, then adjusted capture time plus one second for the JPG helper modified stamp and plus two seconds for the ARW helper modified stamp.
- The JPEG/ARW top index modified timestamps at `0x22` and root timestamp at `0x1a` are updated to those helper modified stamps.

## Observed Behavior

- Same-length folder/path edits can be patched directly in `.BNP` and `.INP`.
- Deleting in camera marks image records inactive; it does not immediately remove path strings.
- `Recover Image DB`:
  - adds unindexed files copied from PC
  - removes inactive/deleted records
  - can index a PC-created valid Sony-style folder
  - leaves `.INT` unchanged for normal add/recover cases
  - regenerates `.INT` if `AVF_INFO` is missing
- Full `AVF_INFO` regeneration from `DCIM` alone works.
- After full regeneration, `.BNP` and `.INP` can differ byte-for-byte while both contain the same active image paths.

## Useful Snapshots

- Baseline after folder restructure:
  `/home/ryu/sony-card-db-backups/20260622-211007-camera-connected`
- After one JPG shot:
  `/home/ryu/sony-card-db-backups/20260622-211250-after-one-jpg`
- After one RAW+JPG shot:
  `/home/ryu/sony-card-db-backups/20260622-211847-after-one-raw-jpg`
- After new camera folder plus one JPG:
  `/home/ryu/sony-card-db-backups/20260622-212210-after-new-folder-one-jpg`
- Before/after PC-added JPG recovery:
  `/home/ryu/sony-card-db-backups/20260622-212446-before-pc-added-jpg`
  `/home/ryu/sony-card-db-backups/20260622-212704-after-recover-pc-added-jpg`
- After camera delete one JPG:
  `/home/ryu/sony-card-db-backups/20260622-213145-after-delete-one-jpg`
- After camera delete RAW+JPG:
  `/home/ryu/sony-card-db-backups/20260622-213458-after-delete-raw-jpg`
- Before/after PC-added RAW+JPG recovery:
  `/home/ryu/sony-card-db-backups/20260622-213735-before-pc-added-raw-jpg`
  `/home/ryu/sony-card-db-backups/20260622-213957-after-recover-pc-added-raw-jpg`
- Before/after PC-created folder JPG recovery:
  `/home/ryu/sony-card-db-backups/20260622-214145-before-pc-new-folder-jpg`
  `/home/ryu/sony-card-db-backups/20260622-214413-after-recover-pc-new-folder-jpg`
- Before/after full `AVF_INFO` regeneration:
  `/home/ryu/sony-card-db-backups/20260622-214722-before-avf-info-regeneration`
  `/home/ryu/sony-card-db-backups/20260622-221031-after-avf-info-regeneration`

## Current Tooling

Run from any directory:

```sh
python3 /home/ryu/sony-avf-tools/sony_avf.py summary /run/media/ryu/disk
python3 /home/ryu/sony-avf-tools/sony_avf.py verify /run/media/ryu/disk
python3 /home/ryu/sony-avf-tools/sony_avf.py recover-plan /run/media/ryu/disk
python3 /home/ryu/sony-avf-tools/sony_avf.py recover /run/media/ryu/disk --write
python3 /home/ryu/sony-avf-tools/sony_avf.py list /run/media/ryu/disk/AVF_INFO/AVIN0001.BNP --folder 18060622
python3 /home/ryu/sony-avf-tools/sony_avf.py diff before.BNP after.BNP --active-only
```

## Experimental PC Recovery

`recover-plan` and `recover --write` are still-image-only.

Currently supported write operations:

- mark active DB records inactive when their JPG/ARW file is gone
- add unindexed JPG files
- add unindexed RAW+JPG pairs with camera-matching helper blocks
- update discovered JPEG/ARW top index counts
- update top JPEG/ARW index lists, allocation bitmap, and Sony-style import helper records
- write both `AVIN0001.BNP` and `AVIN0001.INP`
- create a full `AVF_INFO` backup before writing

Currently refused:

- adding new RAW/ARW-only records
- rebuilding video indexes
- rebuilding `.INT` from scratch

The writer has been tested in `/tmp` sandboxes for:

- JPG-only addition
- PC-removed image marked inactive
- RAW+JPG addition
- ARW-only additions refused

Camera test on 2026-06-23:

- First PC-generated JPG add produced a camera image DB error.
- Album saw the new image but showed it as unable to display.
- Failed state snapshot:
  `/home/ryu/sony-card-db-backups/20260623-085113-after-camera-check-pc-add-error`
- After camera `Recover Image DB`, the image displayed normally.
- Repaired state snapshot:
  `/home/ryu/sony-card-db-backups/20260623-085526-after-camera-recover-pc-add-jpg`
- Diff showed the missing pieces:
  - the image record must be fifth in a five-record import block
  - top JPEG index list must receive the new group ID
  - file size field must be `file_size << 16`, not the raw 32-bit byte size

RAW+JPG camera test on 2026-06-23:

- Added `18160623/DSC07775.JPG` and `18160623/DSC07775.ARW` as byte-for-byte copies of existing `17960622/DSC09998.JPG` and `.ARW`.
- PC-generated paired import block passed camera Image DB Check.
- Camera displayed the image, but album still labeled it as JPG rather than RAW+JPG.
- Running camera `Recover Image DB` made no byte changes to `AVIN0001.BNP`, `.INP`, or `.INT`.
- This test is ambiguous because the added pair is an exact duplicate of an already-indexed pair. Sony may use internal image identity/content metadata for RAW+JPG grouping beyond `AVF_INFO`.
- Snapshot before camera recovery:
  `/home/ryu/sony-card-db-backups/20260623-092437-after-camera-check-rawpair-shows-jpg-only`
- Snapshot after camera recovery:
  `/home/ryu/sony-card-db-backups/20260623-092858-after-camera-recover-rawpair-still-jpg-only`

Unique RAW+JPG camera shot on 2026-06-23:

- User shot `18260623/DSC00001.JPG` and `18260623/DSC00001.ARW`.
- Snapshot:
  `/home/ryu/sony-card-db-backups/20260623-094405-after-camera-shot-rawjpg-unique`
- Replaying `recover --write` in `/tmp` from pre-shot DB snapshot
  `/home/ryu/sony-card-db-backups/20260623-092858-after-camera-recover-rawpair-still-jpg-only`
  while keeping the new files present produced `AVIN0001.BNP` and `AVIN0001.INP` byte-for-byte identical to the camera-written DB.

```sh
python3 /home/ryu/sony-avf-tools/sony_avf.py recover /tmp/sony-avf-test-jpg --write
python3 /home/ryu/sony-avf-tools/sony_avf.py recover /tmp/sony-avf-test-delete --write
```
