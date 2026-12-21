using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;

internal static class ExtractQdbFinancial
{
    [DllImport("kernel32.dll", CharSet = CharSet.Ansi, SetLastError = true)]
    private static extern IntPtr LoadLibrary(string name);
    [DllImport("kernel32.dll", CharSet = CharSet.Ansi, SetLastError = true)]
    private static extern IntPtr GetProcAddress(IntPtr module, string name);
    [DllImport("kernel32.dll")]
    private static extern uint SetErrorMode(uint mode);
    [DllImport("ole32.dll")]
    private static extern int StgOpenStorage([MarshalAs(UnmanagedType.LPWStr)] string name, IntPtr priority, uint mode, IntPtr exclude, uint reserved, out IStorage storage);

    // Only the vtable slots this helper calls have real signatures; the
    // placeholders keep the slot order and are never invoked.
    [ComImport, Guid("0000000b-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IStorage
    {
        void CreateStreamUnused();
        void OpenStream([MarshalAs(UnmanagedType.LPWStr)] string name, IntPtr reserved1, uint mode, uint reserved2, out System.Runtime.InteropServices.ComTypes.IStream stream);
        void CreateStorageUnused();
        void OpenStorage([MarshalAs(UnmanagedType.LPWStr)] string name, IntPtr priority, uint mode, IntPtr exclude, uint reserved, out IStorage storage);
        void CopyToUnused();
        void MoveElementToUnused();
        void CommitUnused();
        void RevertUnused();
        void EnumElements(uint reserved1, IntPtr reserved2, uint reserved3, out IEnumStatStg entries);
    }

    [ComImport, Guid("0000000d-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IEnumStatStg
    {
        [PreserveSig]
        int Next(uint count, [Out, MarshalAs(UnmanagedType.LPArray)] System.Runtime.InteropServices.ComTypes.STATSTG[] entries, out uint fetched);
    }

    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate IntPtr OpenDb(IntPtr path);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int NumItems(IntPtr db, uint type);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate IntPtr GetSpec(uint type);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate IntPtr GetItem2(IntPtr db, uint type, uint mode, uint key, uint arg5, uint size, IntPtr buffer, IntPtr output);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int FindItem(IntPtr db, uint type, uint arg3, uint arg4, IntPtr key, IntPtr buffer);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int GetString(IntPtr db, uint id, IntPtr output);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int CloseDb(IntPtr db);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int OpenPriceHistory(IntPtr context, IntPtr db, IntPtr pathBase);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate ushort MaximumSecurityRef(IntPtr context, IntPtr db);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int SecurityNameAndSymbol(IntPtr context, IntPtr db, IntPtr name, IntPtr symbol, uint securityRef, uint nameLength);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int CountQuotes(uint securityRef, uint startDate, uint endDate);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int GetQuotes(uint securityRef, uint startDate, uint endDate, int adjust, int maximum, IntPtr quotes);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate double PriceValueToDouble(long price);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int BuildAcctList(uint mask, uint db);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int CountAccounts(uint mask, uint db);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate ushort NthAcctHandle(uint index, uint db, uint mask);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int GetAcctInfo(uint flags, uint db, uint account, IntPtr info);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int GetAcctType(uint flags, uint db, uint account);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int GetAcctSubType(uint flags, uint db, uint account);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate bool AccountTypePredicate(ushort account);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate bool AccountFlag(uint flags, uint db, uint account);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int AccountInfoFlag(uint flags, uint db, uint account, IntPtr name);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int GetCreditCardLimit(uint flags, uint db, uint account, out long cents, IntPtr optional);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate bool InfoFlag(IntPtr info);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int GetDBDataD(IntPtr db, IntPtr input, uint length, out IntPtr output, out uint outputLength, int tryFallbackKeys);
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate void QwFree(ref IntPtr pointer);
    [UnmanagedFunctionPointer(CallingConvention.Cdecl)] private delegate void RegisterItem();
    // qaccess FHGetHeader(a1, db): a1 is unused; db is passed to QDBGetResource(db, 1, header).
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate IntPtr LoadHeader(IntPtr unused, IntPtr db);
    // qaccess _SEC_GetTypeID@8(db, index): index is the 0-based raw 0xB3 byte minus 1.
    [UnmanagedFunctionPointer(CallingConvention.StdCall)] private delegate int SecurityTypeId(IntPtr db, int index);

    private const string AttachmentsArgument = "--attachments";

    private static T Load<T>(IntPtr module, string name) where T : class
    {
        var p = GetProcAddress(module, name);
        if (p == IntPtr.Zero) throw new InvalidOperationException("missing export " + name);
        return (T)(object)Marshal.GetDelegateForFunctionPointer(p, typeof(T));
    }

    public static int Main(string[] args)
    {
        // --attachments decrypts each attachment to output-dir/attachments.
        // Without it no attachment stream is read or decrypted; the record
        // metadata is extracted either way.
        var writeAttachments = Array.IndexOf(args, AttachmentsArgument) >= 0;
        args = Array.FindAll(args, a => a != AttachmentsArgument);
        if (args.Length < 2 || args.Length > 3 ||
            (args.Length == 3 && args[2] != QdbPassword.PasswordStdinArgument))
            throw new ArgumentException(
                "usage: Extract-QdbFinancial.exe input.qdf output-dir [--attachments] [--password-stdin]"
            );
        // Keep unattended exports non-interactive if a native DLL reports an
        // unexpected fault. The process still returns nonzero to PowerShell.
        SetErrorMode(0x8003); // SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX | SEM_NOOPENFILEERRORBOX
        Directory.CreateDirectory(args[1]);
        // qdb.dll imports callbacks and storage helpers from qwutil; load it
        // first to mirror Quicken's module initialization order.
        var util = LoadLibrary("QWUTIL.dll");
        if (util == IntPtr.Zero) throw new InvalidOperationException("LoadLibrary QWUTIL.dll failed");
        var module = LoadLibrary("QDB.dll");
        if (module == IntPtr.Zero) throw new InvalidOperationException("LoadLibrary QDB.dll failed");
        var access = LoadLibrary("qaccess.dll");
        if (access == IntPtr.Zero) throw new InvalidOperationException("LoadLibrary qaccess.dll failed");
        // Category groups (0x146) have no item spec until qaccess registers
        // it; without this QDBNumItems(db, 0x146) is 0. Must precede the open.
        Load<RegisterItem>(access, "?RegisterItem@SuperCategory@@SAXXZ")();
        var open = Load<OpenDb>(module, "QDBOpenDB");
        var openNoPassword = Load<OpenDb>(module, "_QDBNet_OpenDBNoPassword@4");
        var num = Load<NumItems>(module, "QDBNumItems");
        var spec = Load<GetSpec>(module, "QDBGetItemSpec");
        var get = Load<GetItem2>(module, "QDB2GetItem");
        var close = Load<CloseDb>(module, "QDBCloseDB");
        // Read before QDBOpenDB: the storage objects are released on return,
        // and an open root storage makes the QDB open fail.
        var attachmentStreams = writeAttachments
            ? ReadAttachmentStreams(args[0])
            : new List<KeyValuePair<string, byte[]>>();
        var bytes = System.Text.Encoding.Default.GetBytes(args[0] + "\0");
        var path = Marshal.AllocHGlobal(bytes.Length);
        Marshal.Copy(bytes, 0, path, bytes.Length);
        try
        {
            var datafilePassword = QdbPassword.ReadOptionalPassword(args, 2);
            IntPtr db;
            try
            {
                db = QdbPassword.OpenOrThrow(
                    module,
                    path,
                    datafilePassword,
                    p => openNoPassword(p),
                    p => open(p)
                );
            }
            catch (QdbPassword.PasswordRequiredException error)
            {
                Console.Error.WriteLine(error.Message);
                return 4;
            }
            catch (InvalidOperationException error)
            {
                Console.Error.WriteLine(error.Message);
                return 3;
            }
            try
            {
                ExtractType(db, num, spec, get, 0x86, args[1]);
                ExtractType(db, num, spec, get, 0x8e, args[1]);
                ExtractType(db, num, spec, get, 0x50, args[1]);
                ExtractType(db, num, spec, get, 0x80, args[1], true);
                ExtractType(db, num, spec, get, 0x38, args[1]);
                ExtractType(db, num, spec, get, 0x51, args[1]);
                ExtractType(db, num, spec, get, 0x63, args[1]);
                ExtractType(db, num, spec, get, 0x67, args[1]);
                ExtractType(db, num, spec, get, 0x96, args[1]);
                ExtractType(db, num, spec, get, 0x99, args[1]);
                ExtractType(db, num, spec, get, 0x9c, args[1]);
                ExtractType(db, num, spec, get, 0xcb, args[1]);
                ExtractType(db, num, spec, get, 0x146, args[1]);
                ExtractType(db, num, spec, get, 0xad, args[1]);
                ExtractType(db, num, spec, get, 0x13c, args[1], true);
                ExtractType(db, num, spec, get, 0x134, args[1], true);
                ExtractAccountStatus(db, access, args[1]);
                // Paycheck definitions use QDB type 0xc6, separate from transactions.
                ExtractType(db, num, spec, get, 0x0c6, args[1]);
                // Transaction-family companion records.  These are kept in the
                // same decoded directory so the category/split investigation can
                // correlate them with the canonical 0x13c rows.
                foreach (var companion in new uint[] {
                    0x04f, 0x054, 0x055, 0x056, 0x05a, 0x05b, 0x05d, 0x069,
                    0x079, 0x07f, 0x09c, 0x09d, 0x0a0, 0x0a2, 0x0a3, 0x0a4,
                    0x0a5, 0x0a6, 0x0a7, 0x0a8, 0x0a9, 0x0aa, 0x0ab, 0x0ac,
                    0x0ae, 0x0c2, 0x0cc, 0x0cd, 0x0e5, 0x0e7, 0x0e9,
                    0x0eb, 0x0ee, 0x0ef, 0x0f0, 0x0f1, 0x0f2, 0x0f3, 0x0f4,
                    0x0f5,
                    0xb1, 0xb2, 0xb3, 0xb4, 0xb5, 0xb6, 0xb7, 0xb8, 0xb9,
                    0xba, 0xbb, 0xbc, 0xbd, 0xbe, 0xf7, 0xf8, 0xf9,
                    0x113, 0x123, 0x127, 0x128, 0x12b, 0x12c, 0x12d, 0x12e,
                    0x135, 0x136, 0x137, 0x138, 0x139, 0x13a, 0x13b
                }) ExtractType(db, num, spec, get, companion, args[1]);
                ExtractAnnotations(db, num, spec, get, args[1]);
                ExtractLotContinuations(db, Load<FindItem>(module, "QDBFindItem"), args[1]);
                if (writeAttachments) DecryptAttachments(db, module, util, attachmentStreams, args[1]);
                ExtractTransactionStrings(db, args[1]);
                ExtractSecurityPrices(db, access, args[0], args[1]);
                ExtractSecurityTypes(db, access, args[1]);
            }
            catch (UnsupportedRecordTypeException error)
            {
                Console.Error.WriteLine(error.Message);
                return 5;
            }
            finally { close(db); }
            return 0;
        }
        finally { Marshal.FreeHGlobal(path); }
    }

    private static void ExtractAccountStatus(IntPtr db, IntPtr access, string outputDir)
    {
        // The account catalog APIs use the qaccess current-database global,
        // while the status accessors also accept the explicit QDB handle.
        QaccessDatabaseGlobal.Set(access, db);
        var build = Load<BuildAcctList>(access, "ACCT_BuildAcctList");
        var countAccounts = Load<CountAccounts>(access, "ACCT_CountAccounts");
        var nth = Load<NthAcctHandle>(access, "_ACCT_GetNthAcctHandle@12");
        var getInfo = Load<GetAcctInfo>(access, "ACCT_GetAcctInfoFromHandle");
        var getAcctType = Load<GetAcctType>(access, "ACCT_GetAcctType");
        var getAcctSubType = Load<GetAcctSubType>(access, "ACCT_GetSubType");
        var isClosed = Load<AccountFlag>(access, "_ACCT_IsClosed@12");
        var isSeparate = Load<AccountFlag>(access, "ACCT_IsHidden");
        var isHiddenInBar = Load<AccountFlag>(access, "ACCT_IsHiddenInBar");
        var isHiddenInList = Load<AccountFlag>(access, "_ACCT_IsHiddenInList@12");
        var isTaxDeferred = Load<AccountInfoFlag>(access, "ACCT_IsTaxDeferred");
        var isSingleMutualFund = Load<AccountFlag>(access, "ACCT_IsInvestMF");
        var getCreditCardLimit = Load<GetCreditCardLimit>(access, "ACCT_GetCreditCardLimit");
        // These flag accessors are retained as a native validation path.  The
        // three-argument accessors above are the values written to the sidecar.
        var closedFlag = Load<InfoFlag>(access, "_ACCT_IsClosedFlag@4");
        var separateFlag = Load<InfoFlag>(access, "ACCT_IsHiddenFlag");
        var hiddenBarFlag = Load<InfoFlag>(access, "ACCT_IsHiddenInBarFlag");
        var hiddenListFlag = Load<InfoFlag>(access, "_ACCT_IsHiddenInListFlag@4");
        if (build(0x3f, unchecked((uint)db.ToInt32())) == 0)
            throw new InvalidOperationException("ACCT_BuildAcctList failed");
        var count = countAccounts(0x3f, unchecked((uint)db.ToInt32()));
        if (count < 0 || count > 10000)
            throw new InvalidOperationException("unexpected account count: " + count);
        var info = Marshal.AllocHGlobal(0x1000);
        try
        {
            using (var writer = new StreamWriter(
                Path.Combine(outputDir, "qdb-account-status.tsv"), false,
                new System.Text.UTF8Encoding(false)))
            {
                writer.WriteLine("qdb_handle\taccount_type\taccount_subtype\tis_closed\tis_separate\tis_hidden_in_bar\tis_hidden_in_list\tira_type\tis_tax_deferred\tis_single_mutual_fund\tcredit_limit_cents\tdescription");
                for (uint index = 0; index < (uint)count; index++)
                {
                    var handle = nth(0x3f, unchecked((uint)db.ToInt32()), index);
                    for (var offset = 0; offset < 0x1000; offset++) Marshal.WriteByte(info, offset, 0);
                    var result = getInfo(0, unchecked((uint)db.ToInt32()), handle, info);
                    if (result == 0) continue;
                    var accountType = getAcctType(0, 0, handle);
                    if (accountType < 0 || accountType > 255)
                        throw new InvalidOperationException("unexpected account type for handle " + handle);
                    // ACCT_GetSubType returns a legacy packed value whose low byte is the subtype;
                    // subtype 3 is House and subtype 5 is Vehicle in the observed UI.
                    var accountSubtype = getAcctSubType(0, 0, handle) & 0xff;
                    var infoType = Marshal.ReadInt32(info, 6);
                    var infoSubtype = Marshal.ReadByte(info, 0x102);
                    if (infoType != accountType || infoSubtype != accountSubtype)
                        throw new InvalidOperationException("account type/subtype mismatch for handle " + handle);
                    var iraCode = unchecked((ushort)Marshal.ReadInt16(info, 0x109));
                    var taxDeferred = isTaxDeferred(0, unchecked((uint)db.ToInt32()), handle, IntPtr.Zero);
                    var singleMutualFund = isSingleMutualFund(0, unchecked((uint)db.ToInt32()), handle);
                    long creditLimitCents = 0;
                    if (accountType == 3 && getCreditCardLimit(0, unchecked((uint)db.ToInt32()), handle, out creditLimitCents, IntPtr.Zero) == 0)
                        throw new InvalidOperationException("ACCT_GetCreditCardLimit failed for handle " + handle);
                    var closed = isClosed(0, unchecked((uint)db.ToInt32()), handle);
                    var separate = isSeparate(0, unchecked((uint)db.ToInt32()), handle);
                    var hiddenBar = isHiddenInBar(0, unchecked((uint)db.ToInt32()), handle);
                    var hiddenList = isHiddenInList(0, unchecked((uint)db.ToInt32()), handle);
                    // Verify that the high-level accessors agree with the raw
                    // status bits.  A mismatch indicates a native ABI/version
                    // change and must not silently corrupt the export.
                    if (closed != closedFlag(info) || separate != separateFlag(info) ||
                        hiddenBar != hiddenBarFlag(info) || hiddenList != hiddenListFlag(info))
                        throw new InvalidOperationException("account status flag mismatch for handle " + handle);
                    writer.WriteLine(
                        handle.ToString(CultureInfo.InvariantCulture) + "\t" +
                        accountType.ToString(CultureInfo.InvariantCulture) + "\t" +
                        accountSubtype.ToString(CultureInfo.InvariantCulture) + "\t" +
                        (closed ? "1" : "0") + "\t" +
                        (separate ? "1" : "0") + "\t" +
                        (hiddenBar ? "1" : "0") + "\t" +
                        (hiddenList ? "1" : "0") + "\t" +
                        (accountType == 5 && accountSubtype == 2 ? iraCode.ToString(CultureInfo.InvariantCulture) : "") + "\t" +
                        (taxDeferred != 0 ? "1" : "0") + "\t" +
                        (singleMutualFund ? "1" : "0") + "\t" +
                        (accountType == 3 ? creditLimitCents.ToString(CultureInfo.InvariantCulture) : "") + "\t" +
                        // Account info +0x3B: the description (0x0a3 +0x1E), NUL-terminated ANSI.
                        string.Join(" ", (Marshal.PtrToStringAnsi(IntPtr.Add(info, 0x3B)) ?? "").Split((char[])null, StringSplitOptions.RemoveEmptyEntries)));
                }
            }
        }
        finally { Marshal.FreeHGlobal(info); }
    }

    // Attachment bytes are streams under Attach/Txn in the outer compound
    // file, which qdb.dll does not read. Returns (stream path, encrypted bytes).
    // ponytail: holds every attachment in memory; stream them one at a time if
    // files with hundreds of MB of attachments show up.
    private static List<KeyValuePair<string, byte[]>> ReadAttachmentStreams(string file)
    {
        var result = new List<KeyValuePair<string, byte[]>>();
        IStorage root;
        var hr = StgOpenStorage(file, IntPtr.Zero, 0x20 /* READ | SHARE_DENY_WRITE */, IntPtr.Zero, 0, out root);
        if (hr != 0)
        {
            Console.WriteLine("attachments: StgOpenStorage returned 0x" + hr.ToString("x"));
            return result;
        }
        IStorage attach = null;
        IStorage txn = null;
        try
        {
            try
            {
                root.OpenStorage("Attach", IntPtr.Zero, 0x10 /* READ | SHARE_EXCLUSIVE */, IntPtr.Zero, 0, out attach);
                attach.OpenStorage("Txn", IntPtr.Zero, 0x10, IntPtr.Zero, 0, out txn);
            }
            catch (COMException)
            {
                return result; // no transaction attachments
            }
            ReadStreams(txn, "Attach/Txn", result);
        }
        finally
        {
            if (txn != null) Marshal.FinalReleaseComObject(txn);
            if (attach != null) Marshal.FinalReleaseComObject(attach);
            Marshal.FinalReleaseComObject(root);
        }
        Console.WriteLine("attachments: streams=" + result.Count);
        return result;
    }

    private static void ReadStreams(IStorage storage, string path, List<KeyValuePair<string, byte[]>> result)
    {
        IEnumStatStg entries;
        storage.EnumElements(0, IntPtr.Zero, 0, out entries);
        var read = Marshal.AllocHGlobal(4);
        try
        {
            var stat = new System.Runtime.InteropServices.ComTypes.STATSTG[1];
            uint fetched;
            while (entries.Next(1, stat, out fetched) == 0 && fetched == 1)
            {
                var name = stat[0].pwcsName;
                if (stat[0].type == 1) // STGTY_STORAGE
                {
                    IStorage child;
                    storage.OpenStorage(name, IntPtr.Zero, 0x10, IntPtr.Zero, 0, out child);
                    try { ReadStreams(child, path + "/" + name, result); }
                    finally { Marshal.FinalReleaseComObject(child); }
                }
                else if (stat[0].type == 2) // STGTY_STREAM
                {
                    System.Runtime.InteropServices.ComTypes.IStream stream;
                    storage.OpenStream(name, IntPtr.Zero, 0x10, 0, out stream);
                    try
                    {
                        var buffer = new byte[checked((int)stat[0].cbSize)];
                        Marshal.WriteInt32(read, 0, 0);
                        stream.Read(buffer, buffer.Length, read);
                        if (Marshal.ReadInt32(read, 0) != buffer.Length)
                            throw new InvalidOperationException("short read of attachment stream " + path + "/" + name);
                        result.Add(new KeyValuePair<string, byte[]>(path + "/" + name, buffer));
                    }
                    finally { Marshal.FinalReleaseComObject(stream); }
                }
            }
        }
        finally
        {
            Marshal.FreeHGlobal(read);
            Marshal.FinalReleaseComObject(entries);
        }
    }

    // Each stream is decrypted by qdb.dll itself (QDB_GetDBDataD, the call
    // Quicken makes), so no key or IV lives here. Writes each file to
    // attachments/<n>.bin and lists it in qdb-attachment-files.tsv; size,
    // sha256 and file are empty when decryption fails.
    private static void DecryptAttachments(IntPtr db, IntPtr qdb, IntPtr util, List<KeyValuePair<string, byte[]>> streams, string outputDir)
    {
        var decrypt = Load<GetDBDataD>(qdb, "_QDB_GetDBDataD@24");
        var free = Load<QwFree>(util, "QW_FPF");
        var filesDirectory = Path.Combine(outputDir, "attachments");
        if (streams.Count > 0) Directory.CreateDirectory(filesDirectory);
        using (var writer = new StreamWriter(Path.Combine(outputDir, "qdb-attachment-files.tsv"), false, new UTF8Encoding(false)))
        using (var sha = SHA256.Create())
        {
            writer.WriteLine("stream_path\tsize\tsha256\tfile");
            for (var index = 0; index < streams.Count; index++)
            {
                var encrypted = streams[index].Value;
                byte[] plain = null;
                var input = Marshal.AllocHGlobal(Math.Max(encrypted.Length, 1));
                try
                {
                    Marshal.Copy(encrypted, 0, input, encrypted.Length);
                    IntPtr output;
                    uint length;
                    // On failure qdb.dll frees the output itself, so only a
                    // successful result is passed to QW_FPF.
                    if (decrypt(db, input, (uint)encrypted.Length, out output, out length, 1) != 0 && output != IntPtr.Zero)
                    {
                        try
                        {
                            plain = new byte[length];
                            Marshal.Copy(output, plain, 0, plain.Length);
                        }
                        finally { free(ref output); }
                    }
                }
                finally { Marshal.FreeHGlobal(input); }
                var file = "";
                if (plain != null)
                {
                    var name = (index + 1).ToString(CultureInfo.InvariantCulture) + ".bin";
                    File.WriteAllBytes(Path.Combine(filesDirectory, name), plain);
                    file = "attachments/" + name;
                }
                if (plain == null) Console.WriteLine("attachment could not be decrypted: " + streams[index].Key);
                writer.WriteLine(
                    CleanField(streams[index].Key) + "\t" +
                    (plain == null ? "" : plain.Length.ToString(CultureInfo.InvariantCulture)) + "\t" +
                    (plain == null ? "" : BitConverter.ToString(sha.ComputeHash(plain)).Replace("-", "").ToLowerInvariant()) + "\t" +
                    file);
            }
        }
    }

    // Notes/flags (0x113), attachment lists (0x14e) and attachment metadata
    // (0x14d) are variable-length, so ExtractType's fixed read would cut them.
    // As with the other types, QDB2GetItem takes a slot number from 1 to
    // QDBNumItems, and some slots are empty; the record's own key (register
    // ref or attachment qid) is its first uint32. Written in the QVAR layout
    // as qdb-type-XXX-full.bin, with the slot number as the QVAR key.
    private static void ExtractAnnotations(IntPtr db, NumItems num, GetSpec spec, GetItem2 get, string outputDir)
    {
        foreach (var type in new uint[] { 0x113, 0x14e, 0x14d })
        {
            var count = num(db, type);
            var itemSpec = spec(type);
            var baseSize = itemSpec == IntPtr.Zero ? 0 : Marshal.ReadInt32(itemSpec, 0x20);
            if (count < 0 || baseSize <= 0 || baseSize > 0x100000)
            {
                Console.WriteLine(string.Format("type=0x{0:x} skipped: count={1} base-size={2}", type, count, baseSize));
                continue; // not in this build
            }
            var written = 0;
            var output = Marshal.AllocHGlobal(4);
            try
            {
                using (var stream = File.Create(Path.Combine(outputDir, string.Format("qdb-type-{0:x3}-full.bin", type))))
                using (var writer = new BinaryWriter(stream))
                {
                    writer.Write(Encoding.ASCII.GetBytes("QVAR"));
                    writer.Write(1);
                    writer.Write(baseSize);
                    writer.Write(0);
                    for (uint key = 1; key <= (uint)count; key++)
                    {
                        var row = ReadVariableItem(db, get, type, key, baseSize, output);
                        if (row == null) continue;
                        writer.Write(key);
                        writer.Write(row.Length);
                        writer.Write(row);
                        written++;
                    }
                    stream.Position = 12;
                    writer.Write(written);
                }
            }
            finally { Marshal.FreeHGlobal(output); }
            Console.WriteLine(string.Format("type=0x{0:x} slots={1} items={2} base-size={3}", type, count, written, baseSize));
        }
    }

    // Lot assignments (0xf9) are keyed (acquisition register ref, seq). The
    // slot walk in qdb-type-0f9.bin holds only seq 0; an acquisition closed by
    // more than 10 transactions continues in seq 1, 2, ... Look those up by
    // key, the way Quicken's own reader does, for every ref the slots hold.
    private static void ExtractLotContinuations(IntPtr db, FindItem find, string outputDir)
    {
        var source = Path.Combine(outputDir, "qdb-type-0f9.bin");
        if (!File.Exists(source)) return;
        var data = File.ReadAllBytes(source);
        if (data.Length < 8) return;
        var size = BitConverter.ToInt32(data, 0); var count = BitConverter.ToInt32(data, 4);
        if (size < 8 || count < 0 || 8L + (long)size * count != data.Length) return;
        var refs = new SortedSet<uint>();
        for (int i = 0; i < count; i++)
        {
            var r = BitConverter.ToUInt32(data, 8 + i * size);
            if (r != 0) refs.Add(r);
        }
        var key = Marshal.AllocHGlobal(8);
        var buffer = Marshal.AllocHGlobal(size);
        var rows = new List<byte[]>();
        try
        {
            foreach (var r in refs)
                for (ushort seq = 1; seq != 0; seq++)
                {
                    Marshal.WriteInt32(key, 0, unchecked((int)r));
                    Marshal.WriteInt16(key, 4, unchecked((short)seq));
                    Marshal.WriteInt16(key, 6, 0);
                    Marshal.Copy(new byte[size], 0, buffer, size);
                    if (find(db, 0xf9, 0, 0, key, buffer) == 0) break;
                    var row = new byte[size];
                    Marshal.Copy(buffer, row, 0, size);
                    if (BitConverter.ToUInt32(row, 0) != r || BitConverter.ToUInt16(row, 4) != seq) break;
                    rows.Add(row);
                }
        }
        finally { Marshal.FreeHGlobal(buffer); Marshal.FreeHGlobal(key); }
        using (var stream = File.Create(Path.Combine(outputDir, "qdb-type-0f9-continued.bin")))
        using (var writer = new BinaryWriter(stream))
        {
            writer.Write(size);
            writer.Write(rows.Count);
            foreach (var row in rows) writer.Write(row);
        }
        Console.WriteLine(string.Format("type=0xf9 refs={0} continuations={1}", refs.Count, rows.Count));
    }

    // Reads one item, growing the buffer to the size QDB2GetItem reports.
    // Returns null when the key has no item.
    private static byte[] ReadVariableItem(IntPtr db, GetItem2 get, uint type, uint key, int size, IntPtr output)
    {
        while (true)
        {
            var buffer = Marshal.AllocHGlobal(size);
            try
            {
                Marshal.Copy(new byte[size], 0, buffer, size);
                Marshal.WriteInt32(output, 0, 0);
                if (get(db, type, 0, key, 0, (uint)size, buffer, output) == IntPtr.Zero) return null;
                var actual = Marshal.ReadInt32(output, 0);
                if (actual > 0x100000)
                    throw new InvalidOperationException(string.Format("type 0x{0:x} key {1}: invalid size {2}", type, key, actual));
                if (actual <= size)
                {
                    var row = new byte[size];
                    Marshal.Copy(buffer, row, 0, size);
                    return row;
                }
                size = actual;
            }
            finally { Marshal.FreeHGlobal(buffer); }
        }
    }

    private static string CleanField(string value)
    {
        return (value ?? "").Replace('\t', ' ').Replace('\r', ' ').Replace('\n', ' ');
    }

    private static string QuoteDate(uint word)
    {
        var year = 1900 + (int)((word >> 16) & 0xff);
        var month = (int)((word >> 8) & 0xff);
        var day = (int)(word & 0xff);
        try { return new DateTime(year, month, day).ToString("yyyy-MM-dd", CultureInfo.InvariantCulture); }
        catch (ArgumentOutOfRangeException) { return ""; }
    }

    private static string PriceText(double value, bool optional)
    {
        if (Double.IsNaN(value) || Double.IsInfinity(value) || (optional && value == 0.0)) return "";
        return value.ToString("R", CultureInfo.InvariantCulture);
    }

    // qaccess exposes the security catalog from the open QDB and the embedded
    // .QPH stream through its price-history API.  SIOpenPriceHistory appends
    // ".QPH" itself, so pass the QDF path without its extension; when Quicken
    // structured storage is active this resolves the bundle's .QPH stream.
    private static void ExtractSecurityPrices(IntPtr db, IntPtr access, string qdfPath, string outputDir)
    {
        var openPriceHistory = Load<OpenPriceHistory>(access, "_SIOpenPriceHistory@12");
        var maximumSecurityRef = Load<MaximumSecurityRef>(access, "SIGetMaximumSecurityRef");
        var securityNameAndSymbol = Load<SecurityNameAndSymbol>(access, "_SIGetSecurityNameAndSymbol@24");
        var countQuotes = Load<CountQuotes>(access, "SICountQuotes");
        var getQuotes = Load<GetQuotes>(access, "SIGetQuotes");
        var priceValueToDouble = Load<PriceValueToDouble>(access, "PriceValueToDouble");
        var basePath = Path.Combine(
            Path.GetDirectoryName(qdfPath) ?? "",
            Path.GetFileNameWithoutExtension(qdfPath)
        );
        var baseBytes = System.Text.Encoding.Default.GetBytes(basePath + "\0");
        var basePointer = Marshal.AllocHGlobal(baseBytes.Length);
        Marshal.Copy(baseBytes, 0, basePointer, baseBytes.Length);
        try
        {
            if (openPriceHistory(IntPtr.Zero, db, basePointer) == 0)
                throw new InvalidOperationException("SIOpenPriceHistory could not open the embedded .QPH stream");
        }
        finally { Marshal.FreeHGlobal(basePointer); }

        var fullNames = ReadFullSecurityNames(Path.Combine(outputDir, "qdb-type-0f2.bin"));
        var name = Marshal.AllocHGlobal(256);
        var symbol = Marshal.AllocHGlobal(64);
        var securityCount = 0;
        var quoteCount = 0;
        var utf8 = new System.Text.UTF8Encoding(false);
        try
        {
            using (var securities = new StreamWriter(Path.Combine(outputDir, "qdb-securities.tsv"), false, utf8))
            using (var prices = new StreamWriter(Path.Combine(outputDir, "qdb-price-history.tsv"), false, utf8))
            {
                securities.WriteLine("qdb_security_ref\tname\tsymbol");
                prices.WriteLine("qdb_security_ref\tprice_date\tprice\thigh\tlow\tvolume");
                var maximum = maximumSecurityRef(IntPtr.Zero, db);
                for (uint securityRef = 1; securityRef <= maximum; securityRef++)
                {
                    for (var index = 0; index < 256; index++) Marshal.WriteByte(name, index, 0);
                    for (var index = 0; index < 64; index++) Marshal.WriteByte(symbol, index, 0);
                    if (securityNameAndSymbol(IntPtr.Zero, db, name, symbol, securityRef, 255) == 0)
                        continue;
                    // SIGetSecurityNameAndSymbol stops at 32 bytes whatever
                    // nameLength says; take the 0xf2 name when it extends it.
                    var securityName = Marshal.PtrToStringAnsi(name) ?? "";
                    string fullName;
                    if (fullNames.TryGetValue(securityRef, out fullName) &&
                        fullName.Length > securityName.Length && fullName.StartsWith(securityName, StringComparison.Ordinal))
                        securityName = fullName;
                    securities.WriteLine(
                        securityRef.ToString(CultureInfo.InvariantCulture) + "\t" +
                        CleanField(securityName) + "\t" +
                        CleanField(Marshal.PtrToStringAnsi(symbol))
                    );
                    securityCount++;

                    var count = countQuotes(securityRef, 0, UInt32.MaxValue);
                    if (count <= 0) continue;
                    if (count > 10000000)
                        throw new InvalidOperationException("unreasonable quote count for security " + securityRef + ": " + count);
                    var quotes = Marshal.AllocHGlobal(checked(count * 32));
                    try
                    {
                        var returned = getQuotes(securityRef, 0, UInt32.MaxValue, 0, count, quotes);
                        if (returned < 0 || returned > count)
                            throw new InvalidOperationException("invalid quote result for security " + securityRef + ": " + returned);
                        for (var index = 0; index < returned; index++)
                        {
                            var offset = index * 32;
                            var dateWord = unchecked((uint)Marshal.ReadInt32(quotes, offset));
                            var date = QuoteDate(dateWord);
                            if (date.Length == 0) continue;
                            var price = priceValueToDouble(Marshal.ReadInt64(quotes, offset + 4));
                            var high = priceValueToDouble(Marshal.ReadInt64(quotes, offset + 12));
                            var low = priceValueToDouble(Marshal.ReadInt64(quotes, offset + 20));
                            var volume = Marshal.ReadInt32(quotes, offset + 28);
                            prices.WriteLine(
                                securityRef.ToString(CultureInfo.InvariantCulture) + "\t" + date + "\t" +
                                PriceText(price, false) + "\t" + PriceText(high, true) + "\t" +
                                PriceText(low, true) + "\t" +
                                (volume == 0 ? "" : volume.ToString(CultureInfo.InvariantCulture))
                            );
                            quoteCount++;
                        }
                    }
                    finally { Marshal.FreeHGlobal(quotes); }
                }
            }
        }
        finally
        {
            Marshal.FreeHGlobal(symbol);
            Marshal.FreeHGlobal(name);
        }
        Console.WriteLine("security prices: securities=" + securityCount + " quotes=" + quoteCount);
    }

    // Writes qdb-security-types.tsv: the raw 0xB3 type index from each 0xf2
    // record and the type code qaccess returns for it. The code indexes the
    // investment table of the QDB header, which FHGetHeader loads from the open
    // file. Raw 0 means no type. Indices above 32 are left blank: the table
    // holding entries 1..32 spans header bytes 0x46..0x105 (6-byte entries), and
    // past that qaccess reads the next table. Quicken's own header global is not
    // checked; if the header did not load, qaccess returns 0 (unset) and the
    // Python side writes no label.
    private static void ExtractSecurityTypes(IntPtr db, IntPtr access, string outputDir)
    {
        var source = Path.Combine(outputDir, "qdb-type-0f2.bin");
        if (!File.Exists(source)) return;
        var data = File.ReadAllBytes(source);
        if (data.Length < 8) return;
        var size = BitConverter.ToInt32(data, 0); var count = BitConverter.ToInt32(data, 4);
        if (size != 390 || count < 0 || 8L + (long)size * count > data.Length)
            throw new InvalidOperationException("unexpected qdb-type-0f2.bin layout for security types");
        var loadHeader = Load<LoadHeader>(access, "FHGetHeader");
        var typeId = Load<SecurityTypeId>(access, "_SEC_GetTypeID@8");
        loadHeader(IntPtr.Zero, db);
        var resolved = 0;
        using (var writer = new StreamWriter(Path.Combine(outputDir, "qdb-security-types.tsv"), false, new System.Text.UTF8Encoding(false)))
        {
            writer.WriteLine("qdb_security_ref\tsecurity_type_index\tsecurity_type_code");
            for (var i = 0; i < count; i++)
            {
                var offset = 8 + i * size;
                var securityRef = BitConverter.ToUInt32(data, offset);
                if (securityRef == 0) continue;
                var index = data[offset + 0xB3];
                var code = (index >= 1 && index <= 32) ? typeId(db, index - 1).ToString(CultureInfo.InvariantCulture) : "";
                if (code.Length > 0) resolved++;
                writer.WriteLine(
                    securityRef.ToString(CultureInfo.InvariantCulture) + "\t" +
                    index.ToString(CultureInfo.InvariantCulture) + "\t" + code
                );
            }
        }
        Console.WriteLine("security types: resolved=" + resolved);
    }

    // Type 0xf2 holds one 390-byte record per security: the uint32 security
    // ref at offset 0 and the untruncated ANSI name as a C string at offset 4.
    private static System.Collections.Generic.Dictionary<uint, string> ReadFullSecurityNames(string source)
    {
        var names = new System.Collections.Generic.Dictionary<uint, string>();
        if (!File.Exists(source)) return names;
        var data = File.ReadAllBytes(source); if (data.Length < 8) return names;
        var size = BitConverter.ToInt32(data, 0); var count = BitConverter.ToInt32(data, 4);
        if (size != 390 || count < 0 || 8L + (long)size * count > data.Length) return names;
        for (int i = 0; i < count; i++)
        {
            var off = 8 + i * size;
            var end = Array.IndexOf(data, (byte)0, off + 4, size - 4);
            if (end < 0) end = off + size;
            var text = System.Text.Encoding.Default.GetString(data, off + 4, end - off - 4);
            var securityRef = BitConverter.ToUInt32(data, off);
            if (securityRef != 0 && text.Length > 0) names[securityRef] = text;
        }
        return names;
    }

    private sealed class UnsupportedRecordTypeException : Exception
    {
        public UnsupportedRecordTypeException(string message) : base(message) { }
    }

    private static void ExtractType(IntPtr db, NumItems num, GetSpec spec, GetItem2 get, uint type, string outputDir, bool required = false)
    {
        var count = num(db, type);
        var itemSpec = spec(type);
        var size = itemSpec == IntPtr.Zero ? 0 : Marshal.ReadInt32(itemSpec, 0x20);
        Console.WriteLine(string.Format("type=0x{0:x} count={1} size={2}", type, count, size));
        // A zero count is a legitimately empty table; still write the header so
        // downstream readers see an empty extract rather than a missing one.
        if (count < 0 || size <= 0 || size > 0x100000)
        {
            // Companion types may not exist in every Quicken build; required
            // ones mean qdb.dll does not match the record layout we decode.
            if (!required) return;
            throw new UnsupportedRecordTypeException(string.Format(
                "qdb.dll reported an unusable layout for required record type 0x{0:x} " +
                "(count={1}, size={2}{3}). This Quicken build is probably not supported; " +
                "please report your Quicken version (Help > About).",
                type, count, size, itemSpec == IntPtr.Zero ? ", no item spec" : ""));
        }
        var buffer = Marshal.AllocHGlobal(size);
        var output = Marshal.AllocHGlobal(4);
        var file = Path.Combine(outputDir, string.Format("qdb-type-{0:x3}.bin", type));
        try
        {
            using (var stream = new FileStream(file, FileMode.Create, FileAccess.Write, FileShare.Read))
            {
                var header = BitConverter.GetBytes(size);
                stream.Write(header, 0, header.Length);
                header = BitConverter.GetBytes(count);
                stream.Write(header, 0, header.Length);
                for (uint key = 1; key <= (uint)count; key++)
                {
                    for (int i = 0; i < size; i++) Marshal.WriteByte(buffer, i, 0);
                    Marshal.WriteInt32(output, 0, 0);
                    var item = get(db, type, 0, key, 0, (uint)size, buffer, output);
                    var row = new byte[size];
                    Marshal.Copy(buffer, row, 0, size);
                    stream.Write(row, 0, row.Length);
                    if (key <= 3 || (key % 5000) == 0) Console.WriteLine(string.Format("  key={0} item=0x{1:x} out={2}", key, item.ToInt64(), Marshal.ReadInt32(output)));
                }
            }
        }
        finally { Marshal.FreeHGlobal(output); Marshal.FreeHGlobal(buffer); }
    }

    // The decoded transaction record stores references into QDB's string pool.
    // Offset 0 is the record's primary string/id slot; offset 0xa0 is the
    // category/security/related-string slot used by newer records.  Preserve
    // the reversible id-to-text mapping so Python can distinguish category
    // markers (Quicken stores them with a leading '=') from ordinary strings.
    private static void ExtractTransactionStrings(IntPtr db, string outputDir)
    {
        var ids = new System.Collections.Generic.HashSet<uint>();
        foreach (var sourceName in new[] {
            "qdb-type-13c.bin", "qdb-type-086.bin", "qdb-type-0f7.bin", "qdb-type-0f8.bin",
            "qdb-type-096.bin",
            "qdb-type-0f9.bin", "qdb-type-0b1.bin", "qdb-type-0b2.bin", "qdb-type-0b3.bin",
            "qdb-type-0b4.bin", "qdb-type-0b5.bin", "qdb-type-0b6.bin", "qdb-type-113.bin",
            "qdb-type-123.bin", "qdb-type-127.bin", "qdb-type-128.bin", "qdb-type-135.bin"
        })
        {
            var source = Path.Combine(outputDir, sourceName);
            if (!File.Exists(source)) continue;
            var data = File.ReadAllBytes(source); if (data.Length < 8) continue;
            var size = BitConverter.ToInt32(data, 0); var count = BitConverter.ToInt32(data, 4);
            if (size < 4 || count < 0 || 8L + (long)size * count > data.Length) continue;
            for (int i = 0; i < count; i++)
            {
                var off = 8 + i * size;
                for (int field = 0; field + 4 <= size; field += 4)
                    ids.Add(BitConverter.ToUInt32(data, off + field));
            }
        }
        // Current downloaded transactions have an ordinally paired 0x0b7
        // companion.  Its normalized/user-facing payee and downloaded payee
        // string IDs are stored at 0x63 and 0x67 respectively.
        var payeeSource = Path.Combine(outputDir, "qdb-type-0b7.bin");
        if (File.Exists(payeeSource))
        {
            var payeeData = File.ReadAllBytes(payeeSource);
            if (payeeData.Length >= 8)
            {
                var payeeSize = BitConverter.ToInt32(payeeData, 0);
                var payeeCount = BitConverter.ToInt32(payeeData, 4);
                if (payeeSize >= 0x6b && payeeCount >= 0 &&
                    8L + (long)payeeSize * payeeCount <= payeeData.Length)
                    for (int i = 0; i < payeeCount; i++)
                    {
                        var off = 8 + i * payeeSize;
                        ids.Add(BitConverter.ToUInt32(payeeData, off + 0x63));
                        ids.Add(BitConverter.ToUInt32(payeeData, off + 0x67));
                    }
            }
        }
        // Register transactions hold the payee Quicken actually displays at
        // offset 0x63, after automatic and manual renaming.
        var registerSource = Path.Combine(outputDir, "qdb-type-0f7.bin");
        if (File.Exists(registerSource))
        {
            var registerData = File.ReadAllBytes(registerSource);
            if (registerData.Length >= 8)
            {
                var registerSize = BitConverter.ToInt32(registerData, 0);
                var registerCount = BitConverter.ToInt32(registerData, 4);
                if (registerSize >= 0x67 && registerCount >= 0 &&
                    8L + (long)registerSize * registerCount <= registerData.Length)
                    for (int i = 0; i < registerCount; i++)
                        ids.Add(BitConverter.ToUInt32(registerData, 8 + i * registerSize + 0x63));
            }
        }
        // Category descriptions live in the same string pool as names, but
        // their IDs are stored in the 0x80 catalog rather than transaction rows.
        var categorySource = Path.Combine(outputDir, "qdb-type-080.bin");
        if (File.Exists(categorySource))
        {
            var categoryData = File.ReadAllBytes(categorySource);
            if (categoryData.Length >= 8)
            {
                var categorySize = BitConverter.ToInt32(categoryData, 0);
                var categoryCount = BitConverter.ToInt32(categoryData, 4);
                if (categorySize == 850 && categoryCount >= 0 &&
                    8L + (long)categorySize * categoryCount <= categoryData.Length)
                    for (int i = 0; i < categoryCount; i++)
                    {
                        var id = BitConverter.ToUInt32(categoryData, 8 + i * categorySize + 0x2b0);
                        if (id != 0 && id != UInt32.MaxValue) ids.Add(id);
                    }
            }
        }
        // Paycheck definition lines (0x0c6): u16 line count at 0x5b, 77-byte
        // lines from 0x61, each with a memo string ID at line +8.
        var paycheckSource = Path.Combine(outputDir, "qdb-type-0c6.bin");
        if (File.Exists(paycheckSource))
        {
            var paycheckData = File.ReadAllBytes(paycheckSource);
            if (paycheckData.Length >= 8)
            {
                var paycheckSize = BitConverter.ToInt32(paycheckData, 0);
                var paycheckCount = BitConverter.ToInt32(paycheckData, 4);
                if (paycheckSize >= 0x61 && paycheckCount >= 0 &&
                    8L + (long)paycheckSize * paycheckCount <= paycheckData.Length)
                    for (int i = 0; i < paycheckCount; i++)
                    {
                        var off = 8 + i * paycheckSize;
                        var lines = Math.Min((int)BitConverter.ToUInt16(paycheckData, off + 0x5b), (paycheckSize - 0x61) / 0x4d);
                        for (int line = 0; line < lines; line++)
                            ids.Add(BitConverter.ToUInt32(paycheckData, off + 0x61 + line * 0x4d + 8));
                    }
            }
        }
        var getString = Load<GetString>(LoadLibrary("QDB.dll"), "QDBGetString");
        var buffer = Marshal.AllocHGlobal(2048);
        try
        {
            using (var writer = new StreamWriter(Path.Combine(outputDir, "qdb-string-map.tsv"), false, System.Text.Encoding.UTF8))
            {
                foreach (var id in ids)
                {
                    if (id == 0) continue;
                    for (int i = 0; i < 2048; i++) Marshal.WriteByte(buffer, i, 0);
                    if (getString(db, id, buffer) == 0) continue;
                    var bytes = new byte[2048]; Marshal.Copy(buffer, bytes, 0, bytes.Length);
                    var text = System.Text.Encoding.Default.GetString(bytes).Split('\0')[0];
                    if (text.Length > 0) writer.WriteLine(id.ToString() + "\t" + text.Replace("\r", " ").Replace("\n", " "));
                }
            }
        }
        finally { Marshal.FreeHGlobal(buffer); }
    }
}
