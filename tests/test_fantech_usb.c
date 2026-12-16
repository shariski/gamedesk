// Exercise the real Wine runner SDL2 using a virtual raw DS4 USB device.
// Build: clang -arch x86_64 tests/test_fantech_usb.c -o /tmp/test-fantech-usb
// Run: /tmp/test-fantech-usb /path/to/libSDL2-2.0.0.dylib /path/to/gamecontrollerdb.txt
#include <dlfcn.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef struct { uint8_t data[16]; } GUID;
#define LOAD(ret, name, args) ret (*name) args = dlsym(lib, #name); \
    if (!name) { fprintf(stderr, "Missing %s\n", #name); return 2; }

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    void *lib = dlopen(argv[1], RTLD_NOW);
    if (!lib) { fprintf(stderr, "%s\n", dlerror()); return 2; }
    LOAD(int, SDL_Init, (uint32_t));
    LOAD(void, SDL_Quit, (void));
    LOAD(int, SDL_JoystickAttachVirtual, (int, int, int, int));
    LOAD(void *, SDL_JoystickOpen, (int));
    LOAD(GUID, SDL_JoystickGetDeviceGUID, (int));
    LOAD(void, SDL_JoystickGetGUIDString, (GUID, char *, int));
    LOAD(int, SDL_GameControllerAddMapping, (const char *));
    LOAD(void *, SDL_GameControllerOpen, (int));
    LOAD(int, SDL_JoystickSetVirtualButton, (void *, int, uint8_t));
    LOAD(int, SDL_JoystickSetVirtualAxis, (void *, int, int16_t));
    LOAD(int, SDL_JoystickSetVirtualHat, (void *, int, uint8_t));
    LOAD(void, SDL_GameControllerUpdate, (void));
    LOAD(uint8_t, SDL_GameControllerGetButton, (void *, int));
    LOAD(int16_t, SDL_GameControllerGetAxis, (void *, int));

    FILE *file = fopen(argv[2], "r");
    if (!file) return 2;
    char line[4096], selected[4096] = "";
    while (fgets(line, sizeof(line), file)) {
        if (!strncmp(line, "0300d042000f00007005000024020000,", 33) ||
            !strncmp(line, "03000000000f00007005000024020000,", 33))
            snprintf(selected, sizeof(selected), "%s", line);
    }
    fclose(file);
    if (!selected[0]) return 2;
    setenv("SDL_JOYSTICK_MFI", "0", 1);
    setenv("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1", 1);
    if (SDL_Init(0x2200) < 0) return 2;
    int index = SDL_JoystickAttachVirtual(1, 6, 14, 1);
    if (index < 0) return 2;
    char guid[33], mapping[4096];
    SDL_JoystickGetGUIDString(SDL_JoystickGetDeviceGUID(index), guid, sizeof(guid));
    snprintf(mapping, sizeof(mapping), "%s%s", guid, selected + 32);
    if (SDL_GameControllerAddMapping(mapping) < 0) return 2;
    void *joystick = SDL_JoystickOpen(index);
    void *controller = SDL_GameControllerOpen(index);
    if (!joystick || !controller) return 2;
    SDL_JoystickSetVirtualAxis(joystick, 3, -32768);
    SDL_JoystickSetVirtualAxis(joystick, 4, -32768);
    SDL_GameControllerUpdate();

    int failures = 0;
    // SDL controller enums: A,B,X,Y,Back,Guide,Start,L3,R3,L1,R1,D-pad.
    const int expected[] = {2, 0, 1, 3, 9, 10, -1, -1, 4, 6, 7, 8, 5, -1};
    for (int raw = 0; raw < 14; raw++) {
        SDL_JoystickSetVirtualButton(joystick, raw, 1);
        SDL_GameControllerUpdate();
        for (int button = 0; button < 15; button++) {
            int actual = SDL_GameControllerGetButton(controller, button);
            if (actual != (button == expected[raw])) {
                fprintf(stderr, "raw b%d -> controller button %d: got %d\n", raw, button, actual);
                failures++;
            }
        }
        SDL_JoystickSetVirtualButton(joystick, raw, 0);
        SDL_GameControllerUpdate();
    }
    const int axis_map[] = {0, 1, 2, 4, 5, 3};
    for (int raw = 0; raw < 6; raw++) {
        SDL_JoystickSetVirtualAxis(joystick, raw, 32767);
        // Triggers also set their digital button in real DS4 USB reports.
        if (raw == 3 || raw == 4) SDL_JoystickSetVirtualButton(joystick, raw + 3, 1);
        SDL_GameControllerUpdate();
        if (SDL_GameControllerGetAxis(controller, axis_map[raw]) != 32767 ||
            SDL_GameControllerGetButton(controller, 6)) {
            fprintf(stderr, "raw axis %d: wrong axis or false Start\n", raw);
            failures++;
        }
        SDL_JoystickSetVirtualAxis(joystick, raw, raw == 3 || raw == 4 ? -32768 : 0);
        if (raw == 3 || raw == 4) SDL_JoystickSetVirtualButton(joystick, raw + 3, 0);
        SDL_GameControllerUpdate();
    }
    const int hat_bits[] = {1, 4, 8, 2};
    for (int hat = 0; hat < 16; hat++) {
        SDL_JoystickSetVirtualHat(joystick, 0, hat);
        SDL_GameControllerUpdate();
        for (int direction = 0; direction < 4; direction++) {
            if (SDL_GameControllerGetButton(controller, 11 + direction) != !!(hat & hat_bits[direction])) failures++;
        }
        if (SDL_GameControllerGetButton(controller, 6)) failures++;
    }
    SDL_Quit();
    printf("%s: 14 raw buttons, 6 axes with digital triggers, 16 D-pad states (%d failures)\n",
           failures ? "FAIL" : "PASS", failures);
    return failures ? 1 : 0;
}
