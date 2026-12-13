// Keyboard and SDL3 gamepads to the Saturn pad (port 1), through the mapping file input.ini (written with the defaults
// when missing; defaults/input.ini in this folder). Every open gamepad and the keyboard press the same pad. Held
// buttons go to pad_set_live each pass of the window's loop; key and button presses also go to pad_tap, so a press
// released before the next V-blank still reaches the game (p0/src/pad.cpp).
//
// Default layout: the gamepad's face buttons by position as the project's emulator mapping (Saturn A on the bottom
// button, B on the right, C on the right shoulder, X on the left button, Y on the top, Z on the left shoulder, L and R
// on the triggers); the keyboard on the arrows, Z X C / A S D for A B C / X Y Z, Q and W for L and R, Return for Start.
#include "app.h"
#include "frontend.h"
#include "app_defaults_gen.h"
#include <SDL3/SDL.h>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <sstream>

namespace app {

namespace {
const struct { const char *name; u16 bit; } BUTTONS[] = {
    {"up", PAD_UP}, {"down", PAD_DOWN}, {"left", PAD_LEFT}, {"right", PAD_RIGHT}, {"a", PAD_A}, {"b", PAD_B},
    {"c", PAD_C}, {"x", PAD_X}, {"y", PAD_Y}, {"z", PAD_Z}, {"l", PAD_L}, {"r", PAD_R}, {"start", PAD_START},
};

struct AxisBind { SDL_GamepadAxis axis; int sign; u16 bit; };   // sign 0: a trigger (0..1)

std::string trim(const std::string &s)
{
    size_t a = s.find_first_not_of(" \t"), b = s.find_last_not_of(" \t");
    return a == std::string::npos ? std::string() : s.substr(a, b - a + 1);
}
}  // namespace

// SDL's gamepad button names, and the face buttons by position (SDL's own strings name them after one maker's labels:
// "a" is the bottom button, "b" the right one, "x" the left, "y" the top)
int input_button_from_name(const char *name)
{
    static const struct { const char *pos; SDL_GamepadButton b; } FACE[] = {
        {"south", SDL_GAMEPAD_BUTTON_SOUTH}, {"east", SDL_GAMEPAD_BUTTON_EAST}, {"west", SDL_GAMEPAD_BUTTON_WEST},
        {"north", SDL_GAMEPAD_BUTTON_NORTH},
    };
    for (auto &f : FACE)
        if (!SDL_strcasecmp(name, f.pos)) return f.b;
    return SDL_GetGamepadButtonFromString(name);
}

struct InputMap {
    std::vector<std::pair<SDL_Scancode, u16>> keys;
    std::vector<std::pair<SDL_GamepadButton, u16>> pad_buttons;
    std::vector<AxisBind> axes;
    float deadzone = 0.5f, trigger = 0.3f;
    std::map<SDL_JoystickID, SDL_Gamepad *> pads;
    u16 key_bits[SDL_SCANCODE_COUNT] = {};
    u16 button_bits[SDL_GAMEPAD_BUTTON_COUNT] = {};
};

InputMap *input_load(const std::string &path, std::string &log)
{
    if (!SDL_GetPathInfo(path.c_str(), nullptr)) {
        if (write_text(path, def_input_ini)) log += "wrote the default pad mapping to " + path + "\n";
    }
    Ini ini;
    if (!ini.load(path)) {
        log += "cannot read " + path + "; the built-in defaults are used\n";
        std::string tmp = exe_dir() + "input.default.ini";
        write_text(tmp, def_input_ini);
        ini.load(tmp);
    }
    InputMap *m = new InputMap;
    m->deadzone = (float)ini.getf("options.stick_deadzone", 0.5);
    m->trigger = (float)ini.getf("options.trigger_threshold", 0.3);
    for (auto &b : BUTTONS) {
        std::stringstream ks(ini.get(std::string("keyboard.") + b.name));
        std::string tok;
        while (std::getline(ks, tok, ',')) {
            tok = trim(tok);
            if (tok.empty()) continue;
            SDL_Scancode sc = SDL_GetScancodeFromName(tok.c_str());
            if (sc == SDL_SCANCODE_UNKNOWN) { log += "input.ini: unknown key \"" + tok + "\"\n"; continue; }
            m->keys.push_back({sc, b.bit});
            m->key_bits[sc] |= b.bit;
        }
        std::stringstream gs(ini.get(std::string("gamepad.") + b.name));
        while (std::getline(gs, tok, ',')) {
            tok = trim(tok);
            if (tok.empty()) continue;
            int sign = 0;
            std::string nm = tok;
            if (nm.back() == '+' || nm.back() == '-') { sign = nm.back() == '+' ? 1 : -1; nm.pop_back(); }
            SDL_GamepadButton gb = sign ? SDL_GAMEPAD_BUTTON_INVALID : (SDL_GamepadButton)input_button_from_name(nm.c_str());
            if (gb != SDL_GAMEPAD_BUTTON_INVALID) {
                m->pad_buttons.push_back({gb, b.bit});
                m->button_bits[gb] |= b.bit;
                continue;
            }
            SDL_GamepadAxis ax = SDL_GetGamepadAxisFromString(nm.c_str());
            if (ax == SDL_GAMEPAD_AXIS_INVALID) { log += "input.ini: unknown gamepad control \"" + tok + "\"\n"; continue; }
            m->axes.push_back({ax, sign, b.bit});
        }
    }
    return m;
}

void input_gamepad_added(InputMap *m, uint32_t id, std::string &log)
{
    if (m->pads.count(id)) return;
    SDL_Gamepad *g = SDL_OpenGamepad(id);
    if (!g) return;
    m->pads[id] = g;
    const char *n = SDL_GetGamepadName(g);
    log += std::string("gamepad connected: ") + (n ? n : "?") + "\n";
}

void input_gamepad_removed(InputMap *m, uint32_t id)
{
    auto it = m->pads.find(id);
    if (it == m->pads.end()) return;
    SDL_CloseGamepad(it->second);
    m->pads.erase(it);
}

bool input_owns_scancode(InputMap *m, int sc) { return sc >= 0 && sc < SDL_SCANCODE_COUNT && m->key_bits[sc]; }
bool input_owns_button(InputMap *m, int b) { return b >= 0 && b < SDL_GAMEPAD_BUTTON_COUNT && m->button_bits[b]; }

void input_key_down(InputMap *m, int sc)
{
    if (sc >= 0 && sc < SDL_SCANCODE_COUNT && m->key_bits[sc]) pad_tap(0, m->key_bits[sc]);
}

void input_pad_button_down(InputMap *m, int b)
{
    if (b >= 0 && b < SDL_GAMEPAD_BUTTON_COUNT && m->button_bits[b]) pad_tap(0, m->button_bits[b]);
}

void input_frame(InputMap *m)
{
    u16 bits = 0;
    int n = 0;
    const bool *ks = SDL_GetKeyboardState(&n);
    // (Ctrl and Alt make hotkeys, not pad presses; 13 Dec 2026, review: but a Ctrl or Alt key bound to a pad button is that button)
    SDL_Keymod own = 0;
    for (auto &k : m->keys)
        if (k.first < n && ks[k.first])
            own |= k.first == SDL_SCANCODE_LCTRL ? SDL_KMOD_LCTRL : k.first == SDL_SCANCODE_RCTRL ? SDL_KMOD_RCTRL
                 : k.first == SDL_SCANCODE_LALT ? SDL_KMOD_LALT : k.first == SDL_SCANCODE_RALT ? SDL_KMOD_RALT : 0;
    if (!((SDL_GetModState() & ~own) & (SDL_KMOD_CTRL | SDL_KMOD_ALT)))
        for (auto &k : m->keys)
            if (k.first < n && ks[k.first]) bits |= k.second;
    for (auto &p : m->pads) {
        SDL_Gamepad *g = p.second;
        for (auto &b : m->pad_buttons)
            if (SDL_GetGamepadButton(g, b.first)) bits |= b.second;
        for (auto &a : m->axes) {
            float v = (float)SDL_GetGamepadAxis(g, a.axis) / 32767.0f;
            if (a.sign == 0 ? v > m->trigger : v * (float)a.sign > m->deadzone) bits |= a.bit;
        }
    }
    pad_set_live(0, bits);
}

}  // namespace app
