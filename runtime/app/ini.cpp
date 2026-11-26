// The configuration files' format (sf3pc.ini, input.ini): "key = value" lines under [section] headers; # starts a
// comment (also after a value). Keys are read as "section.key".
#include "app.h"
#include <SDL3/SDL.h>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <sstream>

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
    std::ofstream o(path, std::ios::binary);
    if (!o) return false;
    for (auto &l : lines) o << l << "\n";
    return true;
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
