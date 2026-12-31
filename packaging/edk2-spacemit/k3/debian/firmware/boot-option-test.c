/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Host regression for the real BmLoadOption.c and UefiLib.c implementations.
 * Only variable storage, allocation and formatting are mocked.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>

#undef NULL
#include "InternalBm.h"

EFI_GUID gEfiGlobalVariableGuid = EFI_GLOBAL_VARIABLE;
static EFI_RUNTIME_SERVICES Runtime;
EFI_RUNTIME_SERVICES *gRT = &Runtime;
static EFI_STATUS Options[3][0x10000];
static UINT16 Order[3][16];
static UINTN OrderCount[3];
static EFI_STATUS OrderError[3];
static BOOLEAN HasBootNext;
static UINT16 BootNextValue;
static EFI_STATUS BootNextError;
static UINTN Allocations;
static UINTN Probes;

static int EqualAscii (const CHAR16 *Name, const char *Ascii) {
  while (*Name && *Ascii && *Name == (unsigned char)*Ascii) { Name++; Ascii++; }
  return *Name == 0 && *Ascii == 0;
}

static EFI_STATUS CopyVariable (const void *Value, UINTN Size, UINTN *DataSize, void *Data) {
  if (*DataSize < Size) { *DataSize = Size; return EFI_BUFFER_TOO_SMALL; }
  if (Size && Data == NULL) { return EFI_INVALID_PARAMETER; }
  if (Size) { memcpy (Data, Value, Size); }
  *DataSize = Size;
  return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI MockGetVariable (
  CHAR16 *Name, EFI_GUID *Guid, UINT32 *Attributes, UINTN *DataSize, void *Data
  )
{
  static const char *OrderNames[] = { "DriverOrder", "SysPrepOrder", "BootOrder" };
  static const char *Prefixes[] = { "Driver", "SysPrep", "Boot" };
  UINTN Type, Index, Number;
  if (memcmp (Guid, &gEfiGlobalVariableGuid, sizeof (*Guid)) != 0 || Attributes != NULL) { abort (); }
  for (Type = 0; Type < 3; Type++) {
    if (EqualAscii (Name, OrderNames[Type])) {
      if (EFI_ERROR (OrderError[Type])) { return OrderError[Type]; }
      if (!OrderCount[Type]) { return EFI_NOT_FOUND; }
      return CopyVariable (Order[Type], OrderCount[Type] * sizeof (UINT16), DataSize, Data);
    }
  }
  if (EqualAscii (Name, "BootNext")) {
    if (EFI_ERROR (BootNextError)) { return BootNextError; }
    if (!HasBootNext) { return EFI_NOT_FOUND; }
    return CopyVariable (&BootNextValue, sizeof (BootNextValue), DataSize, Data);
  }
  for (Type = 0; Type < 3; Type++) {
    for (Index = 0; Prefixes[Type][Index] && Name[Index] == Prefixes[Type][Index]; Index++) {}
    if (Prefixes[Type][Index]) { continue; }
    Number = 0;
    for (UINTN DigitIndex = 0; DigitIndex < 4; DigitIndex++) {
      CHAR16 Digit = Name[Index + DigitIndex];
      if (Digit >= '0' && Digit <= '9') { Digit -= '0'; }
      else if (Digit >= 'a' && Digit <= 'f') { Digit = Digit - 'a' + 10; }
      else { abort (); }
      Number = (Number << 4) | Digit;
    }
    if (Name[Index + 4] != 0 || *DataSize != 0 || Data != NULL) { abort (); }
    Probes++;
    if (Options[Type][Number] == EFI_BUFFER_TOO_SMALL) { *DataSize = 32; }
    return Options[Type][Number];
  }
  abort ();
}

VOID *EFIAPI AllocatePool (UINTN Size) {
  void *Value = malloc (Size);
  if (Value) { Allocations++; }
  return Value;
}

VOID EFIAPI FreePool (VOID *Value) {
  if (!Value || !Allocations) { abort (); }
  Allocations--;
  free (Value);
}

UINTN EFIAPI UnicodeSPrint (CHAR16 *Buffer, UINTN Size, const CHAR16 *Format, ...) {
  va_list Args;
  const CHAR16 *Prefix;
  UINTN Number, Index = 0;
  static const char Hex[] = "0123456789abcdef";
  if (!EqualAscii (Format, "%s%04x")) { abort (); }
  va_start (Args, Format);
  Prefix = va_arg (Args, const CHAR16 *);
  Number = va_arg (Args, UINTN);
  va_end (Args);
  while (Prefix[Index]) { Buffer[Index] = Prefix[Index]; Index++; }
  if (Size / sizeof (CHAR16) < Index + 5 || Number > 0xffff) { abort (); }
  for (int Shift = 12; Shift >= 0; Shift -= 4) { Buffer[Index++] = Hex[(Number >> Shift) & 15]; }
  Buffer[Index] = 0;
  return Index;
}

static void Reset (void) {
  if (Allocations) { abort (); }
  for (UINTN Type = 0; Type < 3; Type++) {
    for (UINTN Number = 0; Number < 0x10000; Number++) { Options[Type][Number] = EFI_NOT_FOUND; }
  }
  memset (OrderCount, 0, sizeof (OrderCount));
  memset (OrderError, 0, sizeof (OrderError));
  HasBootNext = FALSE;
  BootNextError = EFI_SUCCESS;
  Runtime.GetVariable = MockGetVariable;
  Probes = 0;
}

static int Check (const char *Name, EFI_BOOT_MANAGER_LOAD_OPTION_TYPE Type, EFI_STATUS Expected, UINT16 Number) {
  UINT16 Actual = 0xa55a;
  EFI_STATUS Status = BmGetFreeOptionNumber (Type, &Actual);
  if (Status != Expected || (Expected == EFI_SUCCESS ? Actual != Number : Actual != 0xa55a) || Allocations) {
    fprintf (stderr, "FAIL %s: status=0x%lx number=%u expected_status=0x%lx expected_number=%u allocations=%lu\n",
             Name, (unsigned long)Status, Actual, (unsigned long)Expected, Number, (unsigned long)Allocations);
    return 1;
  }
  printf ("PASS %s (number=%u, probes=%lu)\n", Name, Actual, (unsigned long)Probes);
  return 0;
}

static int ReproduceOrphan (void) {
  Reset ();
  for (UINTN Index = 0; Index < 7; Index++) { Order[LoadOptionTypeBoot][Index] = Index; }
  OrderCount[LoadOptionTypeBoot] = 7;
  Options[LoadOptionTypeBoot][7] = EFI_BUFFER_TOO_SMALL;
  return Check ("consumed BootNext leaves fwupd Boot0007 intact", LoadOptionTypeBoot, EFI_SUCCESS, 8);
}

int main (int Argc, char **Argv) {
  int Failures = ReproduceOrphan ();
  if (Argc == 2 && strcmp (Argv[1], "--orphan-only") == 0) { return Failures ? 1 : 0; }
  Reset ();
  Failures += Check ("empty namespace uses zero", LoadOptionTypeBoot, EFI_SUCCESS, 0);
  Reset ();
  Order[LoadOptionTypeBoot][0] = 0;
  Order[LoadOptionTypeBoot][1] = 2;
  OrderCount[LoadOptionTypeBoot] = 2;
  Failures += Check ("Order reserves missing entity but preserves holes", LoadOptionTypeBoot, EFI_SUCCESS, 1);
  Reset ();
  HasBootNext = TRUE; BootNextValue = 0;
  Failures += Check ("BootNext reserves missing entity", LoadOptionTypeBoot, EFI_SUCCESS, 1);
  for (UINTN Type = LoadOptionTypeDriver; Type <= LoadOptionTypeSysPrep; Type++) {
    Reset ();
    HasBootNext = TRUE; BootNextValue = 1;
    Options[Type][0] = EFI_BUFFER_TOO_SMALL;
    Failures += Check (Type == LoadOptionTypeDriver ? "orphan Driver and independent BootNext" : "orphan SysPrep and independent BootNext",
                       Type, EFI_SUCCESS, 1);
  }
  Reset ();
  Options[LoadOptionTypeDriver][0] = EFI_BUFFER_TOO_SMALL;
  Failures += Check ("different namespaces can reuse the same number", LoadOptionTypeBoot, EFI_SUCCESS, 0);
  Reset ();
  Options[LoadOptionTypeBoot][0] = EFI_SUCCESS;
  Failures += Check ("successful zero-size probe still means occupied", LoadOptionTypeBoot, EFI_SUCCESS, 1);
  Reset ();
  for (UINTN Number = 0; Number < 0xffff; Number++) { Options[LoadOptionTypeBoot][Number] = EFI_BUFFER_TOO_SMALL; }
  Failures += Check ("last UINT16 number remains usable", LoadOptionTypeBoot, EFI_SUCCESS, 0xffff);
  Reset ();
  for (UINTN Number = 0; Number < 0x10000; Number++) { Options[LoadOptionTypeBoot][Number] = EFI_BUFFER_TOO_SMALL; }
  Failures += Check ("entire namespace exhausted", LoadOptionTypeBoot, EFI_OUT_OF_RESOURCES, 0);
  Reset ();
  Options[LoadOptionTypeBoot][0] = EFI_DEVICE_ERROR;
  Failures += Check ("entity read failure does not allocate", LoadOptionTypeBoot, EFI_DEVICE_ERROR, 0);
  Reset ();
  Options[LoadOptionTypeBoot][0] = EFI_SECURITY_VIOLATION;
  Failures += Check ("entity security failure does not allocate", LoadOptionTypeBoot, EFI_SECURITY_VIOLATION, 0);
  Reset ();
  OrderError[LoadOptionTypeBoot] = EFI_DEVICE_ERROR;
  Failures += Check ("Order read failure does not allocate", LoadOptionTypeBoot, EFI_DEVICE_ERROR, 0);
  Reset ();
  Order[LoadOptionTypeBoot][0] = 0;
  OrderCount[LoadOptionTypeBoot] = 1;
  BootNextError = EFI_DEVICE_ERROR;
  Failures += Check ("BootNext failure frees Order and does not allocate", LoadOptionTypeBoot, EFI_DEVICE_ERROR, 0);
  return Failures ? 1 : 0;
}
