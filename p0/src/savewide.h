// A save's PC-only unit state (wide ids; docs/SAVES.md "The wide key", PC_NATIVE.md section 24).
//
// The game C (decomp/include/wide_ids.h) calls pc_save_out(buf) when X002's x002_save has the file's data in buf, and
// pc_save_in(buf) at the end of x002_load, after the 60 character records are unpacked. The platform keeps the unit planes'
// elements of the 60 characters (plane indices 188-247; the table in savewide.cpp: one line a kind) in the save's container, as the "wide" key of its mod
// record, keyed by the buffer the game reads into (BUP_Read) and writes from (BUP_Write). (15 Dec 2026, P1b A) The same key carries the
// depot's and the deals' count planes (99 of one item; SF3 Decomp pc_sizes.h PC_SZ_DEPOT_COUNTS), a kind each.
// (17 Dec 2026) bt_records, the Bestiary Trackers' state (BT1 B), is one more kind; pc_save_in_kind(buf, kind) writes back that one
// kind (wide_units.h pc_wide_chars_in: a carry-over or an import with no WIDE_* option on, SF3 Decomp bt-carry).
#pragma once
#include "sat.h"
#include <string>

// bup.cpp's hooks
void savewide_read(u32 data, u32 len, const std::string &record);   // BUP_Read put a file (its mod record) at data..data+len
std::string savewide_write(u32 data, u32 len);                      // BUP_Write from data..data+len: the mod record to store ("": the default)
