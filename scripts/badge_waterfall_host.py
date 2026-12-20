"""Host translation of the exact Waterfall and selected Badge provider recipes."""
import json
from pathlib import Path
import sys
from badge_shared_waterfall import CANONICAL_CANVAS, ELF_SHA, UTILITIES, sha, read


def stage(shared, producer, target, runtime, store, scratch, inputs, common, sanitizer, run):
    receipt = read(shared / 'build.json')
    if receipt['source'] != UTILITIES or receipt['source_pins']['canvas_system'] != CANONICAL_CANVAS:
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
    def observe_returns(text, start, end, returned, label):
        if text.count(start) != 1:
            raise ValueError('Ambiguous Waterfall observation anchor: ' + start)
        first = text.index(start) + len(start)
        last = text.index(end, first)
        original = text[first:last]
        if returned not in original:
            raise ValueError('No Waterfall return guard in ' + label)
        # Observe only a branch that already returned; evaluate no Runtime,
        # display or provider expression a second time.
        observed = original.replace(returned, (
            'do { fprintf(stderr,"WATERFALL_ENTRY_REFUSED %s %s:%d\\n",'
            + json.dumps(label) + ',__FILE__,__LINE__); ' + returned + ' } while (0);'))
        return text[:first] + observed + text[last:]

    def observed_file(path, original, content):
        path.write_text('#line 1 ' + json.dumps(str(original)) + '\n' + content)
        track(path)
        return path

    def insert_observation(text, anchor, observation):
        if text.count(anchor) != 1:
            raise ValueError('Ambiguous Waterfall input observation anchor: ' + anchor)
        return text.replace(anchor, anchor + observation, 1)

    ingredients = []
    for i, original in enumerate(receipt['commands']):
        if '-c' not in original:
            continue
        source = track(Path(original[original.index('-c')+1]))
        if source.name == 'SingleFloatDivisionCompat.c':
            # Native host floating-point division is not the Xtensa compiler ABI.
            continue
        if source == shared / 'adapter/adapter.c':
            # Host-only observation: record the precise fail-closed guard
            # without changing its return value or making Runtime calls.
            adapter = scratch / 'waterfall-adapter-observed'
            adapter.mkdir()
            for basename in ('adapter.c', 'foreground_adapter_open.inc'):
                original_input = track(source.parent / basename)
                observed = original_input.read_text()
                observed = observed.replace(
                    'return -1;',
                    'return (fprintf(stderr,"WATERFALL_INIT_REFUSED %s:%d\\n",__FILE__,__LINE__),-1);')
                if basename == 'adapter.c':
                    observed = observe_returns(observed, 'bool portable_sdr_lifecycle_start(void) {',
                                               '\n}\n', 'return false;', 'lifecycle')
                    observed = '#include <stdio.h>\n#line 1 ' + json.dumps(str(original_input)) + '\n' + observed
                    (adapter / basename).write_text(observed)
                    track(adapter / basename)
                else:
                    observed_file(adapter / basename, original_input, observed)
            matches = [Path(p) for p in receipt['dependencies']
                       if Path(p).name == 'rf_capability_canvas_adapter.inc']
            if len(matches) != 1:
                raise ValueError('Expected exact Waterfall canvas adapter source')
            canvas_adapter = track(matches[0])
            observed = insert_observation(canvas_adapter.read_text(),
                ' int status=rf_canvas_input_open(&rf_canvas);',
                '\n fprintf(stderr,"BADGE_CANVAS_OPEN status=%d active=%d owned=%d\\n",'
                'status,rf_canvas.input_active,rf_canvas.input_owned);')
            observed_file(adapter / canvas_adapter.name, canvas_adapter, observed)
            source = adapter / 'adapter.c'
        if source.name == 'waterfall.c':
            application = track(source.with_name('rf_application.inc'))
            observed = observe_returns(application.read_text(), '\nvoid app_main(void){',
                                       '\n waterfall_log("SDR app enter");', 'return;', 'application')
            entry_dir = scratch / 'waterfall-entry-observed'
            entry_dir.mkdir()
            observed_file(entry_dir / application.name, application, observed)
            source = observed_file(entry_dir / source.name, source, source.read_text())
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
            source = track(source)
            extra = []
            if install == 'canvas-raster':
                originals = source.parent
                trace = scratch / 'waterfall-raster-observed'
                trace.mkdir()
                header = track(originals / 'canvas_provider.h')
                next_start = 'static int32_t canvas_provider_next(void*ctx,uint64_t s,risc_canvas_event_v1*out){'
                original = header.read_text()
                if original.count(next_start) != 1:
                    raise ValueError('Missing unique Canvas next entry')
                # Recursive gap handling stays in the original implementation.
                original = original.replace(next_start,
                    'static int32_t canvas_provider_next_impl(void*ctx,uint64_t s,risc_canvas_event_v1*out){')
                original = original.replace('return canvas_provider_next(ctx,s,out);',
                                            'return canvas_provider_next_impl(ctx,s,out);')
                anchor = '\nstatic int32_t canvas_provider_present'
                if original.count(anchor) != 1:
                    raise ValueError('Missing unique Canvas present entry')
                wrapper = ('\n' + next_start + '\n'
                    ' canvas_provider*p=ctx;static unsigned calls;'
                    ' int32_t rc=canvas_provider_next_impl(ctx,s,out);\n'
                    ' if(++calls<=8 || !(calls%256))'
                    ' fprintf(stderr,"BADGE_CANVAS_NEXT calls=%u rc=%d bound=%d touch=%d nav=%d gap=%d sent=%d kind=%u\\n",'
                    'calls,rc,p->companion_bound,p->touch!=NULL,p->navigation!=NULL,p->input_gap,p->gap_emitted,'
                    'rc==RISC_CANVAS_OK?(unsigned)out->kind:0u);\n return rc;\n}\n')
                observed_file(trace / header.name, header,
                              original.replace(anchor, wrapper + anchor, 1))
                source = observed_file(trace / source.name, source, '#include <stdio.h>\n' + source.read_text())
                extra = ['-I' + str(originals)]
            run(['cc', '-std=c11', *common, *sanitizer, '-fPIC', '-shared', '-fvisibility=hidden',
                 '-I' + str(include), *extra, *recipe['defines'], source,
                 '-o', store / install / 'driver.elf'])
    finally:
        sys.path.pop(0)
