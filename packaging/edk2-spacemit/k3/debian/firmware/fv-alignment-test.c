// SPDX-License-Identifier: BSD-2-Clause-Patent
// Exercise the real PrePiLib FV extraction with a bounded SEC allocator.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#undef NULL
#include "PrePi.h"
#include <Library/ExtractGuidedSectionLib.h>

#define POOL_SIZE (32U * 1024U * 1024U)
static UINT8 *Pool;
static UINTN Used, CopyAllocations, Published;
static UINT8 *Decoded;
static UINT32 DecodedSize;
static EFI_PHYSICAL_ADDRESS PublishedBase;
static UINT64 PublishedSize;

VOID *EFIAPI AllocatePages (UINTN Pages) {
  UINTN Bytes = EFI_PAGES_TO_SIZE (Pages);
  VOID *Result;
  if (Bytes > POOL_SIZE - Used) return NULL;
  Result = Pool + Used;
  Used += Bytes;
  return Result;
}
VOID *EFIAPI AllocateAlignedPages (UINTN Pages, UINTN Alignment) {
  ++CopyAllocations;
  if (Alignment > EFI_PAGE_SIZE) abort ();
  return AllocatePages (Pages);
}
VOID *EFIAPI CopyMem (VOID *Destination, CONST VOID *Source, UINTN Length) {
  return memmove (Destination, Source, Length);
}
VOID *EFIAPI ZeroMem (VOID *Buffer, UINTN Length) {
  return memset (Buffer, 0, Length);
}
BOOLEAN EFIAPI CompareGuid (CONST GUID *A, CONST GUID *B) {
  return memcmp (A, B, sizeof (*A)) == 0;
}
VOID *EFIAPI GetHobList (VOID) { return NULL; }
VOID *EFIAPI GetNextHob (UINT16 Type, CONST VOID *Start) {
  (void)Type; (void)Start; return NULL;
}
VOID EFIAPI BuildFvHob (EFI_PHYSICAL_ADDRESS Base, UINT64 Length) {
  ++Published; PublishedBase = Base; PublishedSize = Length;
}
VOID EFIAPI BuildFv2Hob (EFI_PHYSICAL_ADDRESS Base, UINT64 Length,
                        CONST EFI_GUID *FvName, CONST EFI_GUID *FileName) {
  (void)FvName; (void)FileName;
  if (Base != PublishedBase || Length != PublishedSize) abort ();
  ++Published;
}
RETURN_STATUS EFIAPI ExtractGuidedSectionGetInfo (
  CONST VOID *Input, UINT32 *Size, UINT32 *Scratch, UINT16 *Attributes) {
  (void)Input; *Size = DecodedSize; *Scratch = 65536; *Attributes = 1;
  return RETURN_SUCCESS;
}
RETURN_STATUS EFIAPI ExtractGuidedSectionDecode (
  CONST VOID *Input, VOID **Output, VOID *Scratch, UINT32 *Authentication) {
  (void)Input; (void)Scratch;
  memcpy (*Output, Decoded, DecodedSize); *Authentication = 0;
  return RETURN_SUCCESS;
}
RETURN_STATUS EFIAPI UefiDecompressGetInfo (
  CONST VOID *Source, UINT32 SourceSize, UINT32 *Size, UINT32 *Scratch) {
  (void)Source; (void)SourceSize; (void)Size; (void)Scratch;
  return RETURN_UNSUPPORTED;
}
RETURN_STATUS EFIAPI UefiDecompress (CONST VOID *Source, VOID *Destination, VOID *Scratch) {
  (void)Source; (void)Destination; (void)Scratch;
  return RETURN_UNSUPPORTED;
}

EFI_STATUS EFIAPI FfsProcessFvFile (EFI_PEI_FILE_HANDLE File);

static UINT8 *ReadFile (const char *Name, UINT32 *Size) {
  FILE *File = fopen (Name, "rb");
  UINT8 *Buffer; long Length;
  if (!File || fseek (File, 0, SEEK_END) || (Length = ftell (File)) <= 0) abort ();
  rewind (File); Buffer = malloc ((size_t)Length);
  if (!Buffer || fread (Buffer, 1, (size_t)Length, File) != (size_t)Length) abort ();
  fclose (File); *Size = (UINT32)Length;
  return Buffer;
}

int main (int Argc, char **Argv) {
  UINT8 *File; UINT32 FileSize; EFI_STATUS Status; UINTN FvOffset;
  int ExpectOom;
  if (Argc != 5) return 2;
  File = ReadFile (Argv[1], &FileSize);
  Decoded = ReadFile (Argv[2], &DecodedSize);
  FvOffset = strtoul (Argv[3], NULL, 0);
  ExpectOom = strcmp (Argv[4], "oom") == 0;
  if (FileSize < sizeof (EFI_FFS_FILE_HEADER) || FvOffset >= DecodedSize ||
      posix_memalign ((void **)&Pool, EFI_PAGE_SIZE, POOL_SIZE)) abort ();
  Status = FfsProcessFvFile (File);
  printf ("status=0x%lx pool_used=%lu realign_copies=%lu published_hobs=%lu\n",
          (unsigned long)Status, (unsigned long)Used,
          (unsigned long)CopyAllocations, (unsigned long)Published);
  if (ExpectOom) {
    return !(Status == EFI_OUT_OF_RESOURCES && CopyAllocations == 1 && Published == 0);
  }
  if (Status != EFI_SUCCESS || Published != 2 || PublishedSize != DecodedSize - FvOffset ||
      memcmp ((VOID *)(UINTN)PublishedBase, Decoded + FvOffset, (size_t)PublishedSize)) return 1;
  // GenSec's padding must keep the FV aligned without a second whole-volume allocation.
  return (FvOffset % 16 == 0 && CopyAllocations != 0);
}
