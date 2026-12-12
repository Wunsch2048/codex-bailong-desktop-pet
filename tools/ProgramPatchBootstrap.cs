// Small offline installer bridge for clients that still require windows-x64.zip.
// The payload is pinned at build time. No download, shell command, directory
// deletion, login access or deployment occurs before the verified app takes over.
using System;
using System.Collections;
using System.Collections.Generic;
using Microsoft.Win32.SafeHandles;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Forms;

[assembly: AssemblyTitle("白龙桌宠程序安装器")]
[assembly: AssemblyProduct("白龙桌宠增强版")]
[assembly: AssemblyCompany("Wunsch2048")]
[assembly: AssemblyDescription("校验程序包后打开安装界面；开机启动由用户选择")]
[assembly: AssemblyVersion("@@VERSION@@.0")]
[assembly: AssemblyFileVersion("@@VERSION@@.0")]

static class ProgramPatchBootstrap {
    const string VersionNumber = "@@VERSION@@";
    const string PayloadSha = "@@PAYLOAD_SHA@@";
    const string MediaPrefix = "outputs/白龙桌宠素材/";
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer { MaxJsonLength = 8388608 };
    static readonly UTF8Encoding Utf8 = new UTF8Encoding(false);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool CreateHardLink(string name, string existing, IntPtr reserved);

    static Dictionary<string,object> Dict(object value) {
        var data = value as Dictionary<string,object>;
        if (data == null) throw new InvalidDataException("补丁说明格式无效");
        return data;
    }
    static string Text(Dictionary<string,object> data,string key) { return Convert.ToString(data[key]); }
    static string Hash(Stream stream) { using (var sha=SHA256.Create()) return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-","").ToLowerInvariant(); }
    static string HashFile(string path) { using(var stream=File.OpenRead(path)) return Hash(stream); }
    static Dictionary<string,object> ReadJson(string path) { return Dict(Json.DeserializeObject(File.ReadAllText(path,Utf8))); }
    static void AtomicJson(string path,object data) {
        Directory.CreateDirectory(Path.GetDirectoryName(path));
        var temp=path+"."+Guid.NewGuid().ToString("N")+".tmp";
        File.WriteAllText(temp,Json.Serialize(data),Utf8);
        if(File.Exists(path)) File.Replace(temp,path,null); else File.Move(temp,path);
    }
    static string Safe(string root,string name) {
        if(String.IsNullOrEmpty(name) || name.Contains("\\") || name.Contains(":") || name.StartsWith("/")) throw new InvalidDataException("补丁路径无效");
        foreach(var part in name.Split('/')) {
            if(part=="" || part=="." || part==".." || part.EndsWith(".") || part.EndsWith(" ") ||
                Regex.IsMatch(part,@"[\x00-\x1f<>""|?*]") || Regex.IsMatch(part,@"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)",RegexOptions.IgnoreCase)) throw new InvalidDataException("补丁文件名无效");
        }
        root=Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar);
        var path=Path.GetFullPath(Path.Combine(root,name.Replace('/',Path.DirectorySeparatorChar)));
        if(!path.StartsWith(root+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("补丁路径越界");
        for(var item=path; item!=null && (item==root || item.StartsWith(root+Path.DirectorySeparatorChar,StringComparison.OrdinalIgnoreCase));item=Path.GetDirectoryName(item)) {
            if(Reparse(item)) throw new InvalidDataException("补丁目录不能使用链接跳转");
        }
        return path;
    }
    static Dictionary<string,object> ZipJson(ZipArchive archive,string name) {
        var entry=archive.GetEntry(name);
        if(entry==null || entry.Length>8388608) throw new InvalidDataException("补丁缺少有效说明");
        using(var stream=entry.Open()) using(var reader=new StreamReader(stream,Utf8)) return Dict(Json.DeserializeObject(reader.ReadToEnd()));
    }
    static bool Matches(string path,Dictionary<string,object> record) {
        return File.Exists(path) && new FileInfo(path).Length==Convert.ToInt64(record["bytes"]) && HashFile(path)==Text(record,"sha256");
    }
    static void Verify(string root,Dictionary<string,object> files) {
        var seen=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach(var name in files.Keys) {
            if(!seen.Add(name) || !Matches(Safe(root,name),Dict(files[name]))) throw new InvalidDataException("暂存文件校验失败："+name);
        }
        foreach(var path in Directory.GetFiles(root,"*",SearchOption.AllDirectories)) {
            var name=path.Substring(root.Length+1).Replace('\\','/');
            if(name!="payload-manifest.json" && !files.ContainsKey(name)) throw new InvalidDataException("暂存目录包含未识别文件");
        }
    }
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode,SetLastError=true)]
    static extern SafeFileHandle CreateFile(string path,uint access,uint share,IntPtr security,uint mode,uint flags,IntPtr template);
    [DllImport("kernel32.dll",SetLastError=true)]
    static extern bool DeviceIoControl(SafeFileHandle handle,uint control,IntPtr input,uint inputSize,
        byte[] output,uint outputSize,out uint returned,IntPtr overlapped);

    static bool Reparse(string path) {
        try { return (File.GetAttributes(path)&FileAttributes.ReparsePoint)!=0; }
        catch(FileNotFoundException) { return false; }
        catch(DirectoryNotFoundException) { return false; }
    }
    static string Plain(string path) {
        for(var item=path;item!=null;item=Path.GetDirectoryName(item))
            if(Reparse(item)) throw new InvalidDataException("安装目录包含未经验证的链接");
        return path;
    }
    static string ExistingDirectory(string path) {
        if(!Reparse(path)) return Plain(path);
        Plain(Path.GetDirectoryName(path));
        using(var handle=CreateFile(path,0,7,IntPtr.Zero,3,0x02200000,IntPtr.Zero)) {
            var buffer=new byte[16384];uint size;
            if(handle.IsInvalid || !DeviceIoControl(handle,0x000900a8,IntPtr.Zero,0,buffer,(uint)buffer.Length,out size,IntPtr.Zero)
               || size<16 || BitConverter.ToUInt32(buffer,0)!=0xa0000003) throw new InvalidDataException("应用目录只支持本地 NTFS 目录联接");
            int offset=16+BitConverter.ToUInt16(buffer,8),length=BitConverter.ToUInt16(buffer,10);
            if(offset+length>size) throw new InvalidDataException("应用目录联接记录无效");
            var target=Encoding.Unicode.GetString(buffer,offset,length);
            if(!Regex.IsMatch(target,@"^\\\?\?\\[A-Za-z]:\\.+")) throw new InvalidDataException("应用目录联接目标必须是本地目录");
            target=Plain(Path.GetFullPath(target.Substring(4)).TrimEnd('\\'));
            if(!Directory.Exists(target)) throw new InvalidDataException("应用目录联接目标不存在");
            return target;
        }
    }
    static bool SamePath(string a,string b) {
        return String.Equals(a,b,StringComparison.OrdinalIgnoreCase);
    }
    static bool BoundDataMatches(string registered,string logical,string physical) {
        if(String.IsNullOrWhiteSpace(registered)||!Path.IsPathRooted(registered)) return false;
        try {
            registered=Path.GetFullPath(registered).TrimEnd('\\');
            return SamePath(registered,logical)||SamePath(ExistingDirectory(registered),physical);
        } catch(IOException) { return false; }
          catch(UnauthorizedAccessException) { return false; }
          catch(ArgumentException) { return false; }
    }
    static bool KnownData(string root) {
        foreach(var name in new[]{"token-usage.sqlite3","codex-watch-state.json","codex-connection-check.json"})
            if(File.Exists(Safe(root,name))) return true;
        foreach(var entry in Directory.EnumerateFiles(root,"token-usage-source-*.sqlite3")) {
            var name=Path.GetFileName(entry);
            if(Regex.IsMatch(name,@"^token-usage-source-[0-9a-f]{16}\.sqlite3$") && File.Exists(Safe(root,name))) return true;
        }
        var path=Safe(root,"settings.json");
        if(!File.Exists(path)||new FileInfo(path).Length>1048576) return false;
        try {
            var settings=ReadJson(path);
            object schema;
            return settings.TryGetValue("schema",out schema) && schema is int && (int)schema==2
                && settings.ContainsKey("ui_animation_mode") && settings.ContainsKey("bubble_mode");
        } catch(ArgumentException) { return false; }
    }
    sealed class InstallLayout {
        internal string Data,Source;
    }
    static InstallLayout ResolveLayout(string local,string version) {
        local=Path.GetFullPath(local);
        var install=Path.Combine(local,"Programs","BailongEnhanced");
        var data=Path.Combine(local,"BailongEnhanced");
        bool isolated=Environment.GetEnvironmentVariable("BAILONG_ISOLATED")=="1";
        if(isolated && (Reparse(install)||Reparse(data))) throw new InvalidDataException("隔离安装目录不能使用目录联接");
        var physicalData=ExistingDirectory(data);
        if(!isolated) {
            using(var key=Microsoft.Win32.Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\BailongEnhanced")) {
                if(key!=null) {
                    var location=key.GetValue("InstallLocation") as string;
                    var boundData=key.GetValue("DataLocation") as string;
                    if(!String.IsNullOrWhiteSpace(location) && Path.IsPathRooted(location)) {
                        location=Path.GetFullPath(location).TrimEnd('\\');
                        if(BoundDataMatches(boundData,data,physicalData) || SamePath(location,install))
                            install=location;
                    }
                }
            }
        }
        bool verified=Reparse(install)||Reparse(data)||!SamePath(Path.GetFileName(install),"BailongEnhanced");
        install=ExistingDirectory(install);
        if(SamePath(install,physicalData) || install.StartsWith(physicalData+"\\",StringComparison.OrdinalIgnoreCase)
           || physicalData.StartsWith(install+"\\",StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException("程序目录和用户数据目录不能相互包含");
        if(Reparse(data) && !KnownData(physicalData)) throw new InvalidDataException("目录联接目标缺少可核验的白龙用户数据");
        var path=Safe(install,"installations.json");
        if(!File.Exists(path)) {
            if(verified) throw new InvalidDataException("目录联接缺少可核验的白龙安装记录");
            return new InstallLayout{Data=physicalData};
        }
        var manifest=ReadJson(path);
        var current=Text(manifest,"current");
        if(!Regex.IsMatch(current,@"^\d+\.\d+\.\d+-[A-Za-z0-9-]+$")) throw new InvalidDataException("现有安装记录无效");
        if(new Version(current.Split('-')[0])>new Version(version)) throw new InvalidOperationException("本机程序版本较新，无需安装此程序补丁。");
        var source=Safe(install,"versions/"+current);
        if(verified) {
            object versions;
            bool listed=false;
            if(manifest.TryGetValue("versions",out versions) && versions is IEnumerable)
                foreach(var entry in (IEnumerable)versions) if(current.Equals(entry)) listed=true;
            if(!listed || !File.Exists(Safe(source,"BailongEnhanced.exe"))) throw new InvalidDataException("目录联接缺少可核验的白龙安装记录");
        }
        return new InstallLayout{Data=physicalData,Source=source};
    }
    internal static string CheckedDataRoot(string local,string version) { return ResolveLayout(local,version).Data; }
    internal static void CheckInstalledVersion(string local,string version) { ResolveLayout(local,version); }
    static string FindMedia(string data,string old,string id,Dictionary<string,object> media) {
        var roots=new List<string>();
        if(old!=null) roots.Add(Safe(old,"outputs/白龙桌宠素材"));
        var pointer=Safe(data,"material-location.json");
        if(File.Exists(pointer)) {
            var value=ReadJson(pointer);var location=Text(value,"path");
            if(Convert.ToInt32(value["schema"])!=1 || !Path.IsPathRooted(location)) throw new InvalidDataException("动画目录配置无效");
            roots.Add(Safe(Plain(Path.GetFullPath(location)),"light/"+id));
        }
        roots.Add(Safe(data,"materials/light/"+id));
        foreach(var root in roots) {
            bool valid=true;
            try { foreach(var pair in media) if(!Matches(Safe(root,pair.Key.Substring(MediaPrefix.Length)),Dict(pair.Value))) {valid=false;break;} }
            catch(IOException) { valid=false; } catch(UnauthorizedAccessException) { valid=false; }
            if(valid) return root;
        }
        return null;
    }
    internal static string StageVerifiedPackage(string payloadPath,string version,string payloadSha) {
        if(!Regex.IsMatch(version,@"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$") || !Regex.IsMatch(payloadSha,"^[0-9a-f]{64}$")) throw new InvalidDataException("程序版本或校验值无效");
        var local=Environment.GetEnvironmentVariable("LOCALAPPDATA");
        if(String.IsNullOrWhiteSpace(local)) throw new InvalidOperationException("无法确定用户数据目录");
        var layout=ResolveLayout(local,version);
        var cache=Safe(layout.Data,"updates/"+version+"/program");Directory.CreateDirectory(cache);
        var archivePath=Safe(cache,"package.zip");
        if(!File.Exists(archivePath)) {
            var pending=Safe(cache,"package."+Guid.NewGuid().ToString("N")+".pending");
            using(var input=payloadPath==null ? Assembly.GetExecutingAssembly().GetManifestResourceStream("Bailong.Program") : File.OpenRead(payloadPath)) {
                if(input==null) throw new InvalidDataException("程序补丁载荷缺失");
                using(var output=File.Create(pending)) input.CopyTo(output);
            }
            if(HashFile(pending)!=payloadSha) throw new InvalidDataException("程序补丁 SHA-256 不匹配");
            File.Move(pending,archivePath);
        }
        if(HashFile(archivePath)!=payloadSha) throw new InvalidDataException("下载缓存的程序补丁已改变");
        using(var archive=ZipFile.OpenRead(archivePath)) {
            var descriptor=ZipJson(archive,"program-update.json");var manifest=ZipJson(archive,"payload-manifest.json");
            if(Text(descriptor,"version")!=version || Text(manifest,"version")!=version || Convert.ToInt32(descriptor["schema"])!=1 || Text(descriptor,"kind")!="program" || !descriptor.ContainsKey("optionalMaterials") || !Convert.ToBoolean(descriptor["optionalMaterials"])) throw new InvalidDataException("程序补丁版本不匹配");
            var files=Dict(manifest["files"]);var core=new Dictionary<string,object>(StringComparer.Ordinal);var media=new Dictionary<string,object>(StringComparer.Ordinal);
            long total=0;
            if(files.Count>20128) throw new InvalidDataException("程序文件数量过多");
            foreach(var value in files.Values) {
                var record=Dict(value);var size=Convert.ToInt64(record["bytes"]);
                if(size<0 || size>=2147483648 || !Regex.IsMatch(Text(record,"sha256"),"^[0-9a-f]{64}$")) throw new InvalidDataException("程序文件校验信息无效");
            }
            foreach(var pair in files) { Safe(cache,pair.Key); if(pair.Key.StartsWith(MediaPrefix,StringComparison.Ordinal)) media.Add(pair.Key,pair.Value); else core.Add(pair.Key,pair.Value); }
            foreach(var value in core.Values) {total+=Convert.ToInt64(Dict(value)["bytes"]);if(total>2147483647) throw new InvalidDataException("程序包展开体积过大");}
            if(!core.ContainsKey("BailongEnhanced.exe") || !core.ContainsKey("app/material_catalog.json") || core.Count>20000) throw new InvalidDataException("程序补丁缺少必要文件");
            var catalog=ZipJson(archive,"app/material_catalog.json");var light=Dict(Dict(catalog["tiers"])["light"]);var id=Text(light,"id");
            if(!Regex.IsMatch(id,"^[0-9a-f]{24}$") || id!=Text(descriptor,"materialId")) throw new InvalidDataException("动画素材标识不匹配");
            int count=0;
            foreach(var item in (IEnumerable)light["files"]) {
                var record=Dict(item);var name=MediaPrefix+Text(record,"path");
                if(!media.ContainsKey(name) || Text(Dict(media[name]),"sha256")!=Text(record,"sha256") || Convert.ToInt64(Dict(media[name])["bytes"])!=Convert.ToInt64(record["bytes"])) throw new InvalidDataException("动画复用清单不匹配");
                count++;if(count>128) throw new InvalidDataException("动画复用清单过大");
            }
            if(count!=media.Count) throw new InvalidDataException("动画复用清单不完整");
            var names=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach(var entry in archive.Entries) {
                Safe(cache,entry.FullName);
                if(!names.Add(entry.FullName) || (entry.FullName!="program-update.json" && entry.FullName!="payload-manifest.json" && !core.ContainsKey(entry.FullName))) throw new InvalidDataException("程序补丁文件重复或越界");
            }
            if(names.Count!=core.Count+2) throw new InvalidDataException("程序补丁文件不完整");
            var source=Safe(cache,"source");
            if(!Directory.Exists(source)) {
                var pending=Safe(cache,"source.pending-"+Guid.NewGuid().ToString("N"));Directory.CreateDirectory(pending);
                foreach(var pair in core) {
                    var record=Dict(pair.Value);var entry=archive.GetEntry(pair.Key);var path=Safe(pending,pair.Key);
                    if(entry==null || entry.Length!=Convert.ToInt64(record["bytes"])) throw new InvalidDataException("程序文件大小不匹配");
                    Directory.CreateDirectory(Path.GetDirectoryName(path));
                    using(var input=entry.Open()) using(var output=File.Create(path)) input.CopyTo(output);
                    if(!Matches(path,record)) throw new InvalidDataException("程序文件 SHA-256 不匹配");
                }
                var oldMedia=FindMedia(layout.Data,layout.Source,id,media);
                var staged=new Dictionary<string,object>(core,StringComparer.Ordinal);
                if(oldMedia!=null) foreach(var pair in media) {
                    var input=Safe(oldMedia,pair.Key.Substring(MediaPrefix.Length));var path=Safe(pending,pair.Key);Directory.CreateDirectory(Path.GetDirectoryName(path));
                    if(!CreateHardLink(path,input,IntPtr.Zero)) File.Copy(input,path);
                    staged.Add(pair.Key,pair.Value);
                }
                manifest["files"]=staged;AtomicJson(Safe(pending,"payload-manifest.json"),manifest);Verify(pending,staged);Directory.Move(pending,source);
            }
            var ready=ReadJson(Safe(source,"payload-manifest.json"));var readyFiles=Dict(ready["files"]);
            if(Text(ready,"version")!=version) throw new InvalidDataException("已有暂存版本不匹配");
            foreach(var pair in core) if(!readyFiles.ContainsKey(pair.Key) || Text(Dict(readyFiles[pair.Key]),"sha256")!=Text(Dict(pair.Value),"sha256")) throw new InvalidDataException("已有暂存程序不匹配");
            foreach(var pair in readyFiles) if(!files.ContainsKey(pair.Key) || Text(Dict(files[pair.Key]),"sha256")!=Text(Dict(pair.Value),"sha256")) throw new InvalidDataException("已有暂存文件清单不匹配");
            if(readyFiles.Count!=core.Count && readyFiles.Count!=files.Count) throw new InvalidDataException("已有暂存动画不完整");
            Verify(source,readyFiles);
            AtomicJson(Safe(cache,"receipt.json"),new {kind="program",version=version,archiveSha256=payloadSha,exeSha256=Text(Dict(files["BailongEnhanced.exe"]),"sha256"),manifestSha256=HashFile(Safe(source,"payload-manifest.json")),materialId=id});
            return source;
        }
    }
    static string Stage(string payloadPath) { return StageVerifiedPackage(payloadPath,VersionNumber,PayloadSha); }
    [STAThread] static int Main(string[] args) {
        string probe=null,payload=null;
        for(int i=0;i<args.Length;i++) {
            if(args[i]=="--stage-only" && i+1<args.Length) probe=args[++i];
            else if(args[i]=="--payload-path" && i+1<args.Length) payload=args[++i];
        }
        bool acquired=false;
        using(var mutex=new Mutex(false,"Local\\BailongProgramPatch-"+VersionNumber)) try {
            try { acquired=mutex.WaitOne(0); } catch(AbandonedMutexException) { acquired=true; }
            if(!acquired) throw new InvalidOperationException("另一个程序补丁正在准备，请稍后重试。");
            var source=Stage(payload);
            if(probe!=null) { AtomicJson(Path.GetFullPath(probe),new {passed=true,version=VersionNumber,source=source,payloadSha256=PayloadSha});return 0; }
            using(var process=Process.Start(new ProcessStartInfo {FileName=Safe(source,"BailongEnhanced.exe"),Arguments="--apply-program-update",WorkingDirectory=source,UseShellExecute=false,CreateNoWindow=false,WindowStyle=ProcessWindowStyle.Normal})) {
                process.WaitForExit();return process.ExitCode;
            }
        } catch(Exception error) {
            if(probe!=null) AtomicJson(Path.GetFullPath(probe),new {passed=false,error=error.Message});
            else MessageBox.Show("程序补丁准备失败："+error.Message+"\n原有程序和用户数据保持可用。","程序补丁包 "+VersionNumber,MessageBoxButtons.OK,MessageBoxIcon.Error);
            return 1;
        } finally { if(acquired) mutex.ReleaseMutex(); }
    }
}
