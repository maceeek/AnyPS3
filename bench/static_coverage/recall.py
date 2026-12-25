"""Which modules of the shader cache (really used in runs) does the static extraction reproduce?

A cached GLSL text depends on run-time state (samplers, targets, fetch mode), its program body does not: constants are read from buffers.
Both sides are reduced to the program body: texture unit numbers and the choice between hardware and manual sampling are removed.
"""
import glob
import os
import re
import struct

SAMPLE = re.compile(r'(?:implicit\d+|textureSample\d*|null_sample_)\([^\n]*?killed\)')
GRADIENT = re.compile(r'(?:gradient\d+|null_gradient_)\((?:a,)?')
UNIT = re.compile(r'gradient\(\d+u,')


def fragment_body(text):
    a = text.find('bool returned=false;')
    b = text.find('\n // scalar output', a)
    if a < 0 or b < 0:
        return None
    body = '\n'.join(line for line in text[a:b].split('\n') if line and not line.startswith(('precise vec4 R', '#define H')))
    body = GRADIENT.sub('gradient(', UNIT.sub('gradient(', SAMPLE.sub('SAMPLE', body)))
    # The fog block is inserted before the program when an instruction reads input 3.
    at = body.find(' if(w[9]!=0u){float coord=')
    if at >= 0:
        end = body.find('q[0].input_[3]=vec4(coord', at)
        end = body.find('\n', end)
        body = body[:at] + body[end + 1:]
    return body


ADDRESS = re.compile(r'if\(isnan\(v\[\d+u\]\) \|\| isinf[^{]*\{[^}]*\}(address_\[\d+u\]\[\d+u\])=int\(floor\(v\[\d+u\]\)\);|(address_\[\d+u\]\[\d+u\])=isnan[^;]*;')
RELATIVE = re.compile(r'\(\((\(\d+u\+uint\(address_\[\d\]\[\d\]\)\)&511u)\)<468u\?(cstate4\(4u\*\(\1\)\)):vec4\(0\)\)')
CHECK = re.compile(r'if\([^{]*\)\{(?:if\(\(atomicOr\(w\[7\],\d+u\)&96u\)==0u\))?atomicOr\(w\[7\],[^;]*;return;\}')


def vertex_program(body):
    """The program without its run-time checks: earlier versions of the translator (still in the cache) tested address registers,
    relative constants, unwritten constants and the instruction budget differently; the instructions themselves are the same."""
    body = ADDRESS.sub(lambda m: (m.group(1) or m.group(2)) + '=v;', body)
    body = RELATIVE.sub(r'\2', body)
    body = re.sub(r'atomicOr\(w\[7\],\d+u\)', 'FAULT', CHECK.sub('', body))
    return '\n'.join(line for line in body.split('\n') if line)


def vertex_body(text):
    a = text.find('void main(){')
    a = text.find('input_[n]=', a)
    a = text.find('\n', a)
    b = text.find('vec3 p=o[0].xyz/o[0].w*', a)
    b2 = text.find('if(any(isnan(o[0]))', a)
    ends = [x for x in (b, b2) if x >= 0]
    return vertex_program(text[a + 1:min(ends)]) if a >= 0 and ends else None


def cached_modules(root):
    """(path, stage, GLSL) of every readable module; the key ends in '...:<stage>:<optimize>:<source>'."""
    for path in sorted(glob.glob(os.path.join(root, 'spv-*.bin'))):
        data = open(path, 'rb').read()
        if data[:8] != b'ANYVK008':
            continue
        size = struct.unpack_from('<Q', data, 16)[0]
        key = data[24:24 + size].decode('utf-8', 'replace')
        at = key.find('#version')
        head = key[:at].split(':')
        yield path, int(head[-3]), key[at:]


def compare(root, glsl):
    """{stage: (static bodies, cached {body: [paths]}, texts without a program body)}"""
    result = {}
    for stage, prefix, reduce_ in ((0, 'vs', vertex_body), (4, 'fs', fragment_body)):
        static = {}
        for path in glob.glob(os.path.join(glsl, prefix + '-*.glsl')):
            static.setdefault(reduce_(open(path).read()), []).append(int(path.rsplit('-', 1)[1][:-5]))
        if None in static:
            raise RuntimeError('a harness text has no program body')
        cached, other = {}, []
        for path, s, text in cached_modules(root):
            if s != stage:
                continue
            body = reduce_(text)
            if body is None:
                other.append((path, len(text)))
            else:
                cached.setdefault(body, []).append(path)
        result[prefix] = (static, cached, other)
    return result
