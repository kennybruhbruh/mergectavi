#include <windows.h>
#include <wintrust.h>
#include <cstdarg>
#include <cstddef>
#include <cwchar>
#include <iterator>
#include <string>

#include "MinHook.h"

namespace {

using LoadLibraryExW_t = HMODULE(WINAPI*)(LPCWSTR, HANDLE, DWORD);
using LoadLibraryW_t = HMODULE(WINAPI*)(LPCWSTR);
using WinVerifyTrust_t = LONG(WINAPI*)(HWND, GUID*, LPVOID);

LoadLibraryExW_t g_origLoadLibraryExW = nullptr;
LoadLibraryW_t g_origLoadLibraryW = nullptr;
WinVerifyTrust_t g_origWinVerifyTrust = nullptr;

HMODULE g_selfModule = nullptr;
std::wstring g_logPath;
std::wstring g_targetPath;
std::wstring g_targetBase;
std::wstring g_xessPath;

CRITICAL_SECTION g_logLock;
bool g_logLockReady = false;
thread_local bool g_inHook = false;

bool EqualsIgnoreCase(const wchar_t* a, const wchar_t* b) {
    while (*a && *b) {
        wchar_t ca = (*a >= L'A' && *a <= L'Z') ? static_cast<wchar_t>(*a + 32) : *a;
        wchar_t cb = (*b >= L'A' && *b <= L'Z') ? static_cast<wchar_t>(*b + 32) : *b;
        if (ca != cb) return false;
        ++a;
        ++b;
    }
    return *a == L'\0' && *b == L'\0';
}

const wchar_t* BaseName(const wchar_t* path) {
    const wchar_t* last = path;
    for (const wchar_t* p = path; *p; ++p) {
        if (*p == L'\\' || *p == L'/') last = p + 1;
    }
    return last;
}

std::wstring DirName(const std::wstring& path) {
    size_t pos = path.find_last_of(L"\\/");
    return (pos == std::wstring::npos) ? L"." : path.substr(0, pos);
}

std::wstring FullPath(const std::wstring& path) {
    wchar_t buf[MAX_PATH * 4]{};
    DWORD len = GetFullPathNameW(path.c_str(), static_cast<DWORD>(std::size(buf)), buf, nullptr);
    return (len > 0 && len < std::size(buf)) ? std::wstring(buf, len) : path;
}

bool MatchesDlssg(const wchar_t* path) {
    if (!path || !*path) return false;
    const wchar_t* base = BaseName(path);
    return EqualsIgnoreCase(base, L"nvngx_dlssg.dll") || EqualsIgnoreCase(base, L"nvngx_dlssg");
}

void Logf(const wchar_t* fmt, ...) {
    if (!g_logLockReady || g_logPath.empty()) return;

    wchar_t msg[2048]{};
    va_list ap;
    va_start(ap, fmt);
    vswprintf(msg, std::size(msg), fmt, ap);
    va_end(ap);

    SYSTEMTIME st{};
    GetLocalTime(&st);

    wchar_t line[2200]{};
    swprintf(line, std::size(line), L"%02u:%02u:%02u.%03u  %ls\r\n",
             st.wHour, st.wMinute, st.wSecond, st.wMilliseconds, msg);

    int utf8Len = WideCharToMultiByte(CP_UTF8, 0, line, -1, nullptr, 0, nullptr, nullptr);
    if (utf8Len <= 1) return;
    std::string utf8(static_cast<size_t>(utf8Len - 1), '\0');
    WideCharToMultiByte(CP_UTF8, 0, line, -1, utf8.data(), utf8Len - 1, nullptr, nullptr);

    EnterCriticalSection(&g_logLock);
    HANDLE h = CreateFileW(g_logPath.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE,
                           nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h != INVALID_HANDLE_VALUE) {
        DWORD written = 0;
        WriteFile(h, utf8.data(), static_cast<DWORD>(utf8.size()), &written, nullptr);
        CloseHandle(h);
    }
    LeaveCriticalSection(&g_logLock);
}

HMODULE WINAPI Hook_LoadLibraryExW(LPCWSTR lpLibFileName, HANDLE hFile, DWORD dwFlags) {
    if (!g_inHook && lpLibFileName && MatchesDlssg(lpLibFileName)) {
        constexpr DWORD kProbeFlags =
            LOAD_LIBRARY_AS_DATAFILE |
            LOAD_LIBRARY_AS_DATAFILE_EXCLUSIVE |
            LOAD_LIBRARY_AS_IMAGE_RESOURCE |
            DONT_RESOLVE_DLL_REFERENCES;

        if (dwFlags & kProbeFlags) {
            Logf(L"[PASS probe] flags=0x%08lX path=%ls", dwFlags, lpLibFileName);
            return g_origLoadLibraryExW(lpLibFileName, hFile, dwFlags);
        }

        g_inHook = true;
        struct ReentrancyGuard {
            ~ReentrancyGuard() { g_inHook = false; }
        } guard;

        if (!g_xessPath.empty() && GetFileAttributesW(g_xessPath.c_str()) != INVALID_FILE_ATTRIBUTES) {
            HMODULE hXess = g_origLoadLibraryExW(g_xessPath.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
            Logf(L"[PRELOAD] %ls -> %p (err=%lu)", g_xessPath.c_str(), hXess, hXess ? 0UL : GetLastError());
        }

        HMODULE hMod = g_origLoadLibraryExW(g_targetPath.c_str(), nullptr, LOAD_WITH_ALTERED_SEARCH_PATH);
        DWORD err = hMod ? 0UL : GetLastError();
        Logf(L"[REDIRECT] orig=%ls (flags=0x%08lX) -> target=%ls -> %p (err=%lu)",
             lpLibFileName, dwFlags, g_targetPath.c_str(), hMod, err);

        if (hMod) {
            return hMod;
        }

        Logf(L"[FALLBACK] Target load failed, falling back to original");
    }
    return g_origLoadLibraryExW(lpLibFileName, hFile, dwFlags);
}

HMODULE WINAPI Hook_LoadLibraryW(LPCWSTR lpLibFileName) {
    if (!g_inHook && lpLibFileName && MatchesDlssg(lpLibFileName)) {
        return Hook_LoadLibraryExW(lpLibFileName, nullptr, 0);
    }
    return g_origLoadLibraryW(lpLibFileName);
}

LONG WINAPI Hook_WinVerifyTrust(HWND hwnd, GUID* pgActionID, LPVOID pWVTData) {
    if (pWVTData) {
        auto* data = reinterpret_cast<WINTRUST_DATA*>(pWVTData);
        if (data->cbStruct >= offsetof(WINTRUST_DATA, pFile) + sizeof(data->pFile) &&
            data->dwUnionChoice == WTD_CHOICE_FILE &&
            data->pFile && data->pFile->pcwszFilePath) {
            const wchar_t* fp = data->pFile->pcwszFilePath;
            const wchar_t* base = BaseName(fp);
            if (MatchesDlssg(fp) || (!g_targetBase.empty() && EqualsIgnoreCase(base, g_targetBase.c_str()))) {
                Logf(L"[TRUST] bypassed WinVerifyTrust for %ls", fp);
                return ERROR_SUCCESS;
            }
        }
    }
    return g_origWinVerifyTrust(hwnd, pgActionID, pWVTData);
}

DWORD WINAPI InitThread(LPVOID) {
    wchar_t modPath[MAX_PATH * 4]{};
    GetModuleFileNameW(g_selfModule, modPath, static_cast<DWORD>(std::size(modPath)));
    std::wstring modsDir = DirName(modPath);

    g_logPath = modsDir + L"\\xefg_redirect.log";
    DeleteFileW(g_logPath.c_str());

    std::wstring defaultTarget = FullPath(modsDir + L"\\..\\xefg_valarck\\dlssg_to_xefg_intel_is_better.dll");
    std::wstring iniPath = modsDir + L"\\xefg_redirect.ini";

    wchar_t iniTarget[MAX_PATH * 4]{};
    GetPrivateProfileStringW(L"Redirect", L"Target", defaultTarget.c_str(),
                             iniTarget, static_cast<DWORD>(std::size(iniTarget)), iniPath.c_str());

    g_targetPath = FullPath(iniTarget);
    g_targetBase = BaseName(g_targetPath.c_str());
    g_xessPath = DirName(g_targetPath) + L"\\libxess_fg.dll";

    Logf(L"xefg_redirect initialized");
    Logf(L"Target: %ls (exists=%d)", g_targetPath.c_str(),
         GetFileAttributesW(g_targetPath.c_str()) != INVALID_FILE_ATTRIBUTES ? 1 : 0);
    Logf(L"XeSS:   %ls (exists=%d)", g_xessPath.c_str(),
         GetFileAttributesW(g_xessPath.c_str()) != INVALID_FILE_ATTRIBUTES ? 1 : 0);

    if (MH_Initialize() != MH_OK) {
        Logf(L"[ERR] MH_Initialize failed");
        return 0;
    }

    HMODULE hKernel = GetModuleHandleW(L"kernelbase.dll");
    if (!hKernel) hKernel = GetModuleHandleW(L"kernel32.dll");

    auto* pLoadEx = reinterpret_cast<void*>(GetProcAddress(hKernel, "LoadLibraryExW"));
    auto* pLoadW = reinterpret_cast<void*>(GetProcAddress(hKernel, "LoadLibraryW"));

    if (pLoadEx) {
        MH_STATUS st = MH_CreateHook(pLoadEx, reinterpret_cast<void*>(&Hook_LoadLibraryExW),
                                     reinterpret_cast<void**>(&g_origLoadLibraryExW));
        Logf(L"Hook LoadLibraryExW: %d", static_cast<int>(st));
    }
    if (pLoadW) {
        MH_STATUS st = MH_CreateHook(pLoadW, reinterpret_cast<void*>(&Hook_LoadLibraryW),
                                     reinterpret_cast<void**>(&g_origLoadLibraryW));
        Logf(L"Hook LoadLibraryW: %d", static_cast<int>(st));
    }

    HMODULE hWintrust = LoadLibraryW(L"wintrust.dll");
    if (hWintrust) {
        auto* pTrust = reinterpret_cast<void*>(GetProcAddress(hWintrust, "WinVerifyTrust"));
        if (pTrust) {
            MH_STATUS st = MH_CreateHook(pTrust, reinterpret_cast<void*>(&Hook_WinVerifyTrust),
                                         reinterpret_cast<void**>(&g_origWinVerifyTrust));
            Logf(L"Hook WinVerifyTrust: %d", static_cast<int>(st));
        }
    }

    MH_STATUS en = MH_EnableHook(MH_ALL_HOOKS);
    Logf(L"MH_EnableHook(ALL): %d", static_cast<int>(en));
    return 0;
}

}  // namespace

extern "C" BOOL APIENTRY DllMain(HMODULE hModule, DWORD reason, LPVOID lpvReserved) {
    if (reason == DLL_PROCESS_ATTACH) {
        DisableThreadLibraryCalls(hModule);
        g_selfModule = hModule;
        InitializeCriticalSection(&g_logLock);
        g_logLockReady = true;

        HANDLE hThread = CreateThread(nullptr, 0, InitThread, nullptr, 0, nullptr);
        if (hThread) CloseHandle(hThread);
    } else if (reason == DLL_PROCESS_DETACH && lpvReserved == nullptr) {
        MH_Uninitialize();
        if (g_logLockReady) {
            DeleteCriticalSection(&g_logLock);
            g_logLockReady = false;
        }
    }
    return TRUE;
}
