// The configuration files' format (sf3pc.ini, input.ini): "key = value" lines under [section] headers; # starts a
// comment (also after a value). Keys are read as "section.key".
#include "app.h"
#include <SDL3/SDL.h>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <sstream>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#endif

namespace app {

static std::string trim(const std::string &s)
{
    size_t a = s.find_first_not_of(" \t\r\n"), b = s.find_last_not_of(" \t\r\n");
    return a == std::string::npos ? std::string() : s.substr(a, b - a + 1);
}

bool Ini::load(const std::string &path)
{
    std::ifstream f(path);
    if (!f) return false;
    std::string line, sec;
    while (std::getline(f, line)) {
        std::string t = trim(line.substr(0, line.find('#')));
        if (t.empty()) continue;
        if (t[0] == '[') { sec = trim(t.substr(1, t.find(']') - 1)); continue; }
        size_t eq = t.find('=');
        if (eq == std::string::npos) continue;
        kv[sec + "." + trim(t.substr(0, eq))] = trim(t.substr(eq + 1));
    }
    return true;
}

std::string Ini::get(const std::string &k, const std::string &def) const
{
    auto it = kv.find(k);
    return it == kv.end() ? def : it->second;
}

int Ini::geti(const std::string &k, int def) const
{
    auto it = kv.find(k);
    return it == kv.end() || it->second.empty() ? def : atoi(it->second.c_str());
}

double Ini::getf(const std::string &k, double def) const
{
    auto it = kv.find(k);
    return it == kv.end() || it->second.empty() ? def : atof(it->second.c_str());
}

bool ini_update(const std::string &path, const std::map<std::string, std::string> &values)
{
    std::ifstream f(path);
    std::vector<std::string> lines;
    std::string line;
    while (f && std::getline(f, line)) lines.push_back(line);
    f.close();
    std::map<std::string, bool> done;
    std::map<std::string, size_t> sec_end;             // a section's last line, for keys it does not have yet
    std::string sec;
    for (size_t i = 0; i < lines.size(); i++) {
        std::string body = lines[i].substr(0, lines[i].find('#'));
        std::string t = trim(body);
        if (t.empty()) continue;
        if (t[0] == '[') { sec = trim(t.substr(1, t.find(']') - 1)); sec_end[sec] = i; continue; }
        sec_end[sec] = i;
        size_t eq = body.find('=');
        if (eq == std::string::npos) continue;
        std::string key = sec + "." + trim(body.substr(0, eq));
        auto it = values.find(key);
        if (it == values.end()) continue;
        std::string comment = lines[i].find('#') != std::string::npos ? lines[i].substr(lines[i].find('#')) : "";
        std::string head = body.substr(0, eq + 1) + " " + it->second;
        if (!comment.empty()) {
            size_t col = body.size();                 // keep the comment's column when the value still fits
            if (head.size() + 1 < col) head.resize(col, ' ');
            else head += "  ";
            head += comment;
        }
        lines[i] = head;
        done[key] = true;
    }
    for (auto &kvp : values) {
        if (done.count(kvp.first)) continue;
        size_t dot = kvp.first.find('.');
        std::string s = kvp.first.substr(0, dot), k = kvp.first.substr(dot + 1);
        auto it = sec_end.find(s);
        if (it == sec_end.end()) {
            lines.push_back("[" + s + "]");
            sec_end[s] = lines.size() - 1;
            it = sec_end.find(s);
        }
        lines.insert(lines.begin() + (long)it->second + 1, k + " = " + kvp.second);
        for (auto &e : sec_end) if (e.second >= it->second + 1 && e.first != s) e.second++;
        it->second++;
    }
    // (13 Dec 2026, review) written beside it and renamed over it: a crash or a full disk mid-write left an empty file (the saves
    // folder and the profile's banks lost)
    const std::string tmp = path + ".tmp";
    {
        std::ofstream o(tmp, std::ios::binary);
        if (!o) return false;
        for (auto &l : lines) o << l << "\n";
        o.flush();
        if (!o) { o.close(); std::remove(tmp.c_str()); return false; }
    }
#ifdef _WIN32
    if (!MoveFileExA(tmp.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) { std::remove(tmp.c_str()); return false; }
#else
    if (std::rename(tmp.c_str(), path.c_str()) != 0) { std::remove(tmp.c_str()); return false; }
#endif
    return true;
}

// a comment-only line that continues the key line above it (the default file indents those under the comment's column)
static bool continues(const std::string &l)
{
    return !l.empty() && l[0] == ' ' && l.find('#') != std::string::npos && trim(l.substr(0, l.find('#'))).empty();
}

// (launcher phase 3, 9 Dec 2026) the keys of DEFAULTS (the program's commented default file) that the file at PATH does not
// have, added with their default value and their comment: a key's line and the comment lines that continue it go at the end
// of their section; a section the file has not got goes at the end, with the comment lines above its header. Every line
// the file has stays as it is. -> the number of keys added (0: the file is not touched), or -1 when it can't be written.
// (An sf3pc.ini the launcher wrote first, or one from an older program, then gets the settings it lacks)
int ini_add_missing(const std::string &path, const char *defaults)
{
    Ini have;
    if (!have.load(path)) return 0;
    std::vector<std::string> lines;
    {
        std::ifstream f(path);
        std::string line;
        while (std::getline(f, line)) lines.push_back(line);
    }
    struct Key { std::string sec, key; std::vector<std::string> text; };
    std::vector<Key> keys;                              // the defaults' keys in order, each with its lines
    std::map<std::string, std::vector<std::string>> sec_head;   // a section's header and the comment lines right above it
    std::istringstream d(defaults);
    std::string line, sec;
    std::vector<std::string> pending;                   // comment lines not yet attached to a key or a header
    bool after_key = false;
    while (std::getline(d, line)) {
        if (!line.empty() && line.back() == '\r') line.pop_back();
        std::string t = trim(line.substr(0, line.find('#')));
        if (t.empty()) {
            if (after_key && continues(line)) { keys.back().text.push_back(line); continue; }
            after_key = false;
            if (line.find('#') != std::string::npos) pending.push_back(line);
            else pending.clear();
            continue;
        }
        after_key = false;
        if (t[0] == '[') {
            sec = trim(t.substr(1, t.find(']') - 1));
            sec_head[sec] = pending;
            sec_head[sec].push_back(line);
            pending.clear();
            continue;
        }
        size_t eq = t.find('=');
        if (eq == std::string::npos) { pending.clear(); continue; }
        keys.push_back(Key{sec, trim(t.substr(0, eq)), pending});
        keys.back().text.push_back(line);
        pending.clear();
        after_key = true;
    }
    std::map<std::string, size_t> sec_end;              // the file's sections: their last key or header line
    sec.clear();
    for (size_t i = 0; i < lines.size(); i++) {
        std::string t = trim(lines[i].substr(0, lines[i].find('#')));
        if (t.empty()) continue;
        if (t[0] == '[') sec = trim(t.substr(1, t.find(']') - 1));
        sec_end[sec] = i;
    }
    int added = 0;
    for (auto &k : keys) {
        if (have.kv.count(k.sec + "." + k.key)) continue;
        auto it = sec_end.find(k.sec);
        if (it == sec_end.end()) {
            if (!lines.empty() && !trim(lines.back()).empty()) lines.push_back("");
            for (auto &h : sec_head[k.sec]) lines.push_back(h);
            sec_end[k.sec] = lines.size() - 1;
            it = sec_end.find(k.sec);
        }
        size_t at = it->second + 1;
        while (at < lines.size() && continues(lines[at])) at++;    // (past the section's last key's own comment lines)
        lines.insert(lines.begin() + (long)at, k.text.begin(), k.text.end());
        for (auto &e : sec_end) if (e.second >= at) e.second += k.text.size();
        it->second = at + k.text.size() - 1;
        added++;
    }
    if (!added) return 0;
    std::ofstream o(path, std::ios::binary);
    if (!o) return -1;
    for (auto &l : lines) o << l << "\n";
    return added;
}

bool write_text(const std::string &path, const char *text)
{
    FILE *f = fopen(path.c_str(), "wb");
    if (!f) return false;
    fputs(text, f);
    fclose(f);
    return true;
}

std::string exe_dir(void)
{
    const char *b = SDL_GetBasePath();
    return b ? std::string(b) : std::string("./");
}

}  // namespace app
