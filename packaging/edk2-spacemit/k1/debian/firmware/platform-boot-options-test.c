/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Execute the real RefreshNvBootOptions, auto-option classifier and option
 * matcher. Only boot-service handles, loader validation and variable I/O are
 * replaced. The function under test is extracted verbatim into a temp include.
 */
#include <assert.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#undef NULL
#include <Uefi.h>
#include <Pi/PiStatusCode.h>
#include <Pi/PiFirmwareFile.h>
#include <Pi/PiFirmwareVolume.h>
#include "PlatformBootManagerDxe.h"

typedef struct {
  EFI_DEVICE_PATH_PROTOCOL Header;
  HARDDRIVE_DEVICE_PATH Partition;
  CHAR16 Loader[80];
} TEST_PATH;

typedef struct {
  TEST_PATH Path;
  EFI_STATUS LoaderStatus;
} TEST_FILESYSTEM;

static EFI_BOOT_SERVICES BootServices;
EFI_BOOT_SERVICES *gBS = &BootServices;
EFI_GUID gEfiSimpleFileSystemProtocolGuid = EFI_SIMPLE_FILE_SYSTEM_PROTOCOL_GUID;
EFI_GUID mBmAutoCreateBootOptionGuid = {0x8108ac4e, 0x9f11, 0x4d59, {1, 2, 3, 4, 5, 6, 7, 8}};
static EFI_BOOT_MANAGER_LOAD_OPTION Stored[8];
static UINTN StoredCount;
static TEST_FILESYSTEM Filesystems[4];
static UINTN FilesystemCount;
static UINTN Removed[8], RemovedCount, AddedCount, DescriptionWrites, LoaderChecks;
static UINTN Allocations;

VOID *EFIAPI AllocatePool (UINTN Size) {
  VOID *Value = malloc (Size ? Size : 1);
  assert (Value != NULL);
  Allocations++;
  return Value;
}

VOID EFIAPI FreePool (VOID *Value) {
  assert (Value != NULL && Allocations != 0);
  Allocations--;
  free (Value);
}

VOID *EFIAPI AllocateCopyPool (UINTN Size, CONST VOID *Source) {
  VOID *Value = AllocatePool (Size);
  if (Size) { memcpy (Value, Source, Size); }
  return Value;
}

VOID *EFIAPI CopyMem (VOID *Destination, CONST VOID *Source, UINTN Size) {
  return memmove (Destination, Source, Size);
}

VOID *EFIAPI ZeroMem (VOID *Buffer, UINTN Size) { return memset (Buffer, 0, Size); }
INTN EFIAPI CompareMem (CONST VOID *A, CONST VOID *B, UINTN Size) {
  return Size ? memcmp (A, B, Size) : 0;
}

BOOLEAN EFIAPI CompareGuid (CONST GUID *A, CONST GUID *B) {
  return (BOOLEAN)(memcmp (A, B, sizeof (*A)) == 0);
}

UINTN EFIAPI StrLen (CONST CHAR16 *String) {
  UINTN Size = 0;
  while (String[Size] != 0) { Size++; }
  return Size;
}

UINTN EFIAPI StrSize (CONST CHAR16 *String) { return (StrLen (String) + 1) * sizeof (CHAR16); }

INTN EFIAPI StrCmp (CONST CHAR16 *A, CONST CHAR16 *B) {
  while (*A != 0 && *A == *B) { A++; B++; }
  return (INTN)*A - *B;
}

CHAR16 *EFIAPI StrStr (CONST CHAR16 *String, CONST CHAR16 *Search) {
  UINTN Size = StrLen (Search);
  for (; *String; String++) {
    if (StrLen (String) >= Size && !memcmp (String, Search, Size * sizeof (CHAR16))) {
      return (CHAR16 *)String;
    }
  }
  return NULL;
}

static VOID CopyString (CHAR16 *Destination, CONST CHAR16 *Source) {
  memcpy (Destination, Source, StrSize (Source));
}

static VOID CloneOption (EFI_BOOT_MANAGER_LOAD_OPTION *Destination, CONST EFI_BOOT_MANAGER_LOAD_OPTION *Source) {
  *Destination = *Source;
  Destination->Description = AllocateCopyPool (StrSize (Source->Description), Source->Description);
  Destination->FilePath = AllocateCopyPool (sizeof (TEST_PATH), Source->FilePath);
  Destination->OptionalData = AllocateCopyPool (Source->OptionalDataSize, Source->OptionalData);
}

EFI_STATUS EFIAPI EfiBootManagerFreeLoadOption (EFI_BOOT_MANAGER_LOAD_OPTION *Option) {
  if (Option->Description) { FreePool (Option->Description); }
  if (Option->FilePath) { FreePool (Option->FilePath); }
  if (Option->OptionalData) { FreePool (Option->OptionalData); }
  memset (Option, 0, sizeof (*Option));
  return EFI_SUCCESS;
}

EFI_STATUS EFIAPI EfiBootManagerFreeLoadOptions (EFI_BOOT_MANAGER_LOAD_OPTION *Options, UINTN Count) {
  for (UINTN Index = 0; Index < Count; Index++) { EfiBootManagerFreeLoadOption (&Options[Index]); }
  if (Options) { FreePool (Options); }
  return EFI_SUCCESS;
}

EFI_BOOT_MANAGER_LOAD_OPTION *EFIAPI EfiBootManagerGetLoadOptions (
  UINTN *Count, EFI_BOOT_MANAGER_LOAD_OPTION_TYPE Type
  ) {
  assert (Type == LoadOptionTypeBoot);
  *Count = StoredCount;
  if (!StoredCount) { return NULL; }
  EFI_BOOT_MANAGER_LOAD_OPTION *Result = AllocatePool (StoredCount * sizeof (*Result));
  for (UINTN Index = 0; Index < StoredCount; Index++) { CloneOption (&Result[Index], &Stored[Index]); }
  return Result;
}

EFI_STATUS EFIAPI EfiBootManagerDeleteLoadOptionVariable (UINTN Number, EFI_BOOT_MANAGER_LOAD_OPTION_TYPE Type) {
  assert (Type == LoadOptionTypeBoot && RemovedCount < 8);
  Removed[RemovedCount++] = Number;
  return EFI_SUCCESS;
}

EFI_STATUS EFIAPI EfiBootManagerAddLoadOptionVariable (EFI_BOOT_MANAGER_LOAD_OPTION *Option, UINTN Position) {
  assert (Position == (UINTN)-1 && Option != NULL);
  AddedCount++;
  return EFI_SUCCESS;
}

EFI_STATUS EFIAPI EfiBootManagerLoadOptionToVariable (CONST EFI_BOOT_MANAGER_LOAD_OPTION *Option) {
  for (UINTN Index = 0; Index < StoredCount; Index++) {
    if (Stored[Index].OptionNumber == Option->OptionNumber) {
      EfiBootManagerFreeLoadOption (&Stored[Index]);
      CloneOption (&Stored[Index], Option);
      DescriptionWrites++;
      return EFI_SUCCESS;
    }
  }
  abort ();
}

static EFI_STATUS EFIAPI LocateHandles (
  EFI_LOCATE_SEARCH_TYPE SearchType, EFI_GUID *Protocol, VOID *Key, UINTN *Count, EFI_HANDLE **Handles
  ) {
  assert (SearchType == ByProtocol && Protocol == &gEfiSimpleFileSystemProtocolGuid);
  *Count = FilesystemCount;
  *Handles = NULL;
  if (FilesystemCount == 0) { return EFI_NOT_FOUND; }
  *Handles = AllocatePool (FilesystemCount * sizeof (**Handles));
  for (UINTN Index = 0; Index < FilesystemCount; Index++) { (*Handles)[Index] = &Filesystems[Index]; }
  return EFI_SUCCESS;
}

EFI_DEVICE_PATH_PROTOCOL *EFIAPI DevicePathFromHandle (EFI_HANDLE Handle) {
  return (EFI_DEVICE_PATH_PROTOCOL *)&((TEST_FILESYSTEM *)Handle)->Path;
}

UINTN EFIAPI GetDevicePathSize (CONST EFI_DEVICE_PATH_PROTOCOL *DevicePath) { return sizeof (TEST_PATH); }

UINT8 EFIAPI DevicePathType (CONST VOID *Node) {
  return ((CONST EFI_DEVICE_PATH_PROTOCOL *)Node)->Type;
}

UINTN EFIAPI DevicePathNodeLength (CONST VOID *Node) {
  CONST EFI_DEVICE_PATH_PROTOCOL *Path = Node;
  return Path->Length[0] | ((UINTN)Path->Length[1] << 8);
}

UINT16 EFIAPI SetDevicePathNodeLength (VOID *Node, UINTN Length) {
  EFI_DEVICE_PATH_PROTOCOL *Path = Node;
  Path->Length[0] = (UINT8)Length;
  Path->Length[1] = (UINT8)(Length >> 8);
  return (UINT16)Length;
}

HARDDRIVE_DEVICE_PATH *EFIAPI GenericBdsLibGetLastPartitionDevicePathNode (EFI_DEVICE_PATH_PROTOCOL *Path) {
  return &((TEST_PATH *)Path)->Partition;
}

CHAR16 *EFIAPI GenericBdsLibGetFilePathName (EFI_DEVICE_PATH_PROTOCOL *Path) {
  TEST_PATH *Value = (TEST_PATH *)Path;
  return AllocateCopyPool (StrSize (Value->Loader), Value->Loader);
}

EFI_DEVICE_PATH_PROTOCOL *EFIAPI FileDevicePath (EFI_HANDLE Handle, CONST CHAR16 *Name) {
  TEST_PATH *Value = AllocateCopyPool (sizeof (*Value), &((TEST_FILESYSTEM *)Handle)->Path);
  memset (Value->Loader, 0, sizeof (Value->Loader));
  CopyString (Value->Loader, Name);
  return (EFI_DEVICE_PATH_PROTOCOL *)Value;
}

static BOOLEAN IsExpandableBootOption (CONST EFI_DEVICE_PATH_PROTOCOL *Path) {
  return (BOOLEAN)(Path != NULL && DevicePathType (Path) == MEDIA_DEVICE_PATH);
}

static BOOLEAN CompareDevicePath (EFI_DEVICE_PATH_PROTOCOL *A, EFI_DEVICE_PATH_PROTOCOL *B) {
  return (BOOLEAN)(memcmp (A, B, sizeof (TEST_PATH)) == 0);
}

static EFI_STATUS OpenSingleUefiOsLoader (
  EFI_HANDLE Handle, CHAR16 *Name, CHAR16 *Description, EFI_BOOT_MANAGER_LOAD_OPTION **Option
  ) {
  LoaderChecks++;
  assert (Name != NULL && Description == NULL && Option == NULL);
  return ((TEST_FILESYSTEM *)Handle)->LoaderStatus;
}

static CHAR16 *ConstructUefiOsLoaderAddtionalDescription (EFI_HANDLE Handle, CHAR16 *Description) {
  CONST CHAR16 *Text = L"UEFI eMMC";
  return AllocateCopyPool (StrSize (Text), Text);
}

static CHAR16 *ConstructUnicodeString (CONST CHAR16 *Format, ...) {
  va_list Arguments;
  va_start (Arguments, Format);
  CONST CHAR16 *Name = va_arg (Arguments, CONST CHAR16 *);
  CONST CHAR16 *Extra = va_arg (Arguments, CONST CHAR16 *);
  va_end (Arguments);
  UINTN NameSize = StrLen (Name), ExtraSize = StrLen (Extra);
  CHAR16 *Value = AllocatePool ((NameSize + ExtraSize + 4) * sizeof (*Value));
  CopyString (Value, Name);
  Value[NameSize] = ' '; Value[NameSize + 1] = '(';
  CopyString (Value + NameSize + 2, Extra);
  Value[NameSize + ExtraSize + 2] = ')'; Value[NameSize + ExtraSize + 3] = 0;
  return Value;
}

#include "actual-functions.inc"

static EFI_BOOT_MANAGER_LOAD_OPTION MakeOption (UINTN Number, UINT32 PartitionNumber, BOOLEAN Auto, CONST CHAR16 *Name) {
  static CONST UINT8 ManualData[] = {'u', 's', 'e', 'r'};
  EFI_BOOT_MANAGER_LOAD_OPTION Option;
  TEST_PATH Path;
  memset (&Option, 0, sizeof (Option)); memset (&Path, 0, sizeof (Path));
  Path.Header.Type = MEDIA_DEVICE_PATH; Path.Header.SubType = MEDIA_HARDDRIVE_DP;
  SetDevicePathNodeLength (&Path.Header, sizeof (Path));
  SetDevicePathNodeLength (&Path.Partition.Header, sizeof (Path.Partition));
  Path.Partition.PartitionNumber = PartitionNumber;
  CopyString (Path.Loader, L"\\EFI\\debian\\grubriscv64.efi");
  Option.OptionNumber = Number; Option.OptionType = LoadOptionTypeBoot; Option.Attributes = LOAD_OPTION_ACTIVE;
  Option.Description = AllocateCopyPool (StrSize (Name), Name);
  Option.FilePath = AllocateCopyPool (sizeof (Path), &Path);
  Option.OptionalDataSize = Auto ? sizeof (mBmAutoCreateBootOptionGuid) : sizeof (ManualData);
  Option.OptionalData = AllocateCopyPool (Option.OptionalDataSize, Auto ? (VOID *)&mBmAutoCreateBootOptionGuid : (VOID *)ManualData);
  return Option;
}

static VOID Reset (VOID) {
  for (UINTN Index = 0; Index < StoredCount; Index++) { EfiBootManagerFreeLoadOption (&Stored[Index]); }
  assert (Allocations == 0);
  memset (Stored, 0, sizeof (Stored)); memset (Filesystems, 0, sizeof (Filesystems));
  StoredCount = FilesystemCount = RemovedCount = AddedCount = DescriptionWrites = LoaderChecks = 0;
  BootServices.LocateHandleBuffer = LocateHandles;
}

static VOID AddFilesystem (UINT32 Number, EFI_STATUS LoaderStatus) {
  TEST_FILESYSTEM *Fs = &Filesystems[FilesystemCount++];
  Fs->Path.Header.Type = MEDIA_DEVICE_PATH; Fs->Path.Header.SubType = MEDIA_HARDDRIVE_DP;
  SetDevicePathNodeLength (&Fs->Path.Header, sizeof (Fs->Path));
  SetDevicePathNodeLength (&Fs->Path.Partition.Header, sizeof (Fs->Path.Partition));
  Fs->Path.Partition.PartitionNumber = Number;
  CopyString (Fs->Path.Loader, L"\\EFI\\debian\\grubriscv64.efi");
  Fs->LoaderStatus = LoaderStatus;
}

static VOID TestUnavailableManual (CONST char *Name, UINT32 LivePartition, EFI_STATUS Status) {
  Reset ();
  Stored[StoredCount++] = MakeOption (0x10, 1, FALSE, L"My Debian");
  if (LivePartition) { AddFilesystem (LivePartition, Status); }
  EFI_BOOT_MANAGER_LOAD_OPTION *Updated = NULL;
  UINTN Count = 0;
  RefreshNvBootOptions (&Updated, &Count);
  if (RemovedCount != 0) { fprintf (stderr, "%s: refresh deleted user Boot%04zx\n", Name, (size_t)Removed[0]); abort (); }
  assert (Count == 0 && AddedCount == 0 && DescriptionWrites == 0);
  assert (StrCmp (Stored[0].Description, L"My Debian") == 0 && !BmIsAutoCreateBootOption (&Stored[0]));
  if (LivePartition == 1) { assert (LoaderChecks == 1); }
  printf ("PASS %s: user boot entry retained\n", Name);
}

static VOID TestValidManualAndAutomaticRefresh (VOID) {
  Reset ();
  Stored[StoredCount++] = MakeOption (0x10, 1, FALSE, L"My Debian");
  Stored[StoredCount++] = MakeOption (0x20, 2, TRUE, L"Old automatic");
  Stored[StoredCount++] = MakeOption (0x30, 3, TRUE, L"Present automatic");
  AddFilesystem (1, EFI_SUCCESS);
  UINTN Count = 3;
  EFI_BOOT_MANAGER_LOAD_OPTION *Updated = AllocatePool (Count * sizeof (*Updated));
  Updated[0] = MakeOption (0x11, 1, TRUE, L"Duplicate of manual");
  Updated[1] = MakeOption (0x30, 3, TRUE, L"Present automatic");
  Updated[2] = MakeOption (0x40, 4, TRUE, L"New automatic");
  RefreshNvBootOptions (&Updated, &Count);
  assert (Count == 2 && LoaderChecks == 1);
  assert (RemovedCount == 1 && Removed[0] == 0x20 && AddedCount == 1);
  assert (DescriptionWrites == 1 && StrStr (Stored[0].Description, L"UEFI eMMC") != NULL);
  assert (!BmIsAutoCreateBootOption (&Stored[0]) && Stored[0].OptionalDataSize == 4);
  assert (!memcmp (Stored[0].OptionalData, "user", 4));
  assert (((TEST_PATH *)Updated[0].FilePath)->Partition.PartitionNumber == 3);
  assert (((TEST_PATH *)Updated[1].FilePath)->Partition.PartitionNumber == 4);
  EfiBootManagerFreeLoadOptions (Updated, Count);
  puts ("PASS valid user entry retained and duplicate removed; stale automatic deleted; current automatic retained; new automatic added");
}

int main (void) {
  TestUnavailableManual ("no filesystem handles", 0, EFI_SUCCESS);
  TestUnavailableManual ("partition temporarily unenumerated", 2, EFI_SUCCESS);
  TestUnavailableManual ("loader absent", 1, EFI_NOT_FOUND);
  TestUnavailableManual ("invalid PE image", 1, EFI_LOAD_ERROR);
  TestUnavailableManual ("image security verification rejected", 1, EFI_SECURITY_VIOLATION);
  TestValidManualAndAutomaticRefresh ();
  Reset ();
  puts ("PASS all platform boot-option regression fixtures; zero leaked allocations");
  return 0;
}
