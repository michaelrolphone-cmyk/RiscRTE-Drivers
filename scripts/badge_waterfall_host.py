"""Host translation of the exact Waterfall and selected Badge provider recipes."""
from pathlib import Path
import sys
from badge_shared_waterfall import CANVAS_SYSTEM, ELF_SHA, UTILITIES, sha, read


def stage(shared, producer, target, runtime, store, scratch, inputs, common, sanitizer, run):
    receipt = read(shared / 'build.json')
    if receipt['source'] != UTILITIES or receipt['source_pins']['canvas_system'] != CANVAS_SYSTEM:
        raise ValueError('Unexpected canonical source selection')
    if sha(shared / 'waterfall.elf') != ELF_SHA or sha(store / 'waterfall.elf') != ELF_SHA:
        raise ValueError('Waterfall ELF does not match admitted shared bytes')
    def track(path, expected=None):
        path = Path(path)
        digest = sha(path)
        if expected is not None and digest != expected:
            raise ValueError('Changed Waterfall translation input: ' + str(path))
        inputs[str(path)] = digest
        return path
    for name, digest in receipt['dependencies'].items():
        track(name, digest)
    track(shared / 'build.json')
    track(Path(__file__))
    ingredients = []
    for i, original in enumerate(receipt['commands']):
        if '-c' not in original:
            continue
        source = track(Path(original[original.index('-c')+1]))
        if source.name == 'SingleFloatDivisionCompat.c':
            # Native host floating-point division is not the Xtensa compiler ABI.
            continue
        flags = []
        args = iter(original[1:])
        for arg in args:
            if arg.startswith(('-D', '-I')):
                flags.append(arg)
            elif arg == '-include':
                flags.extend((arg, track(next(args))))
        obj = scratch / ('waterfall-' + str(i) + '.o')
        rename = ['-Dapp_main=badge_waterfall_source_main'] if source.name == 'waterfall.c' else []
        run(['cc', '-std=c11', *common, *sanitizer, '-fPIC', '-fvisibility=hidden',
             *flags, *rename, '-c', source, '-o', obj])
        ingredients.append(obj)
    wrapper = scratch / 'waterfall-wrapper.c'
    wrapper.write_text(
        'extern void badge_waterfall_source_main(void);extern void badge_app_enter(const char*);'
        'extern void badge_app_exit(const char*);__attribute__((visibility("default"))) '
        'void app_main(void){badge_app_enter("waterfall");badge_waterfall_source_main();'
        'badge_app_exit("waterfall");}\n')
    run(['cc', *sanitizer, '-shared', *ingredients, wrapper, '-lm', '-o', store / 'waterfall.elf'])
    sys.path.insert(0, str(producer / 'scripts'))
    try:
        from scene_sdk import stage_sdk
        include = stage_sdk(runtime, producer, scratch / 'waterfall-provider-sdk')
        selected = [('canvas-profile', 'compact-color', producer / 'Services/scene_profile/profile.c'),
                    ('canvas-raster', 'canvas-raster', producer / 'Services/canvas_host/host.c'),
                    ('canvas-input', 'canvas-input', producer / 'Services/canvas_input/input.c')]
        for install, built, source in selected:
            provider = target / 'waterfall-providers' / built
            recipe = read(provider / 'build.json')
            if sha(store / install / 'driver.elf') != recipe['sha256']:
                raise ValueError('Host provider not paired with admitted recipe: ' + install)
            for name, digest in recipe['source_sha256'].items():
                track(name, digest)
            for name, digest in recipe['sdk_sha256'].items():
                track(include / name, digest)
            track(provider / 'build.json')
            run(['cc', '-std=c11', *common, *sanitizer, '-fPIC', '-shared', '-fvisibility=hidden',
                 '-I' + str(include), *recipe['defines'], track(source),
                 '-o', store / install / 'driver.elf'])
    finally:
        sys.path.pop(0)
