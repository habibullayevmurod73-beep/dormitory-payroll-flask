' Murod Hisob-kitob (yotoqxona web) ni qayta ishga tushiradi — yashirin, oynasiz.
' Faqat 8090-portdagi dasturni to'xtatadi: kassa boti va HR yordamchiga tegmaydi.
Set sh = CreateObject("WScript.Shell")

sh.Run "powershell -NoProfile -ExecutionPolicy Bypass -Command ""$c = Get-NetTCPConnection -LocalPort 8090 -State Listen -ErrorAction SilentlyContinue; foreach ($x in $c) { $p = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $x.OwningProcess); Stop-Process -Id $x.OwningProcess -Force -ErrorAction SilentlyContinue; if ($p) { $pp = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $p.ParentProcessId); if ($pp -and $pp.Name -eq 'cmd.exe') { Stop-Process -Id $pp.ProcessId -Force -ErrorAction SilentlyContinue } } }""", 0, True

WScript.Sleep 2000
sh.CurrentDirectory = "C:\Users\OTDELKADR\.gemini\antigravity\scratch\yotoqxona_web"
sh.Run "cmd /c START_YOTOQXONA.bat", 0, False
