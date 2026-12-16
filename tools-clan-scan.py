import zlib, re, lzma, json, sys, collections

def load(path):
    raw = open(path, 'rb').read()
    if raw[:3] == b'CWS': return zlib.decompress(raw[8:])
    if raw[:3] == b'ZWS': return lzma.decompress(raw[12:17] + b'\xff' * 8 + raw[17:], format=lzma.FORMAT_ALONE)
    return raw[8:]

def read_string(data, pos):
    length, shift = 0, 0
    while True:
        byte = data[pos]; pos += 1
        length |= (byte & 0x7f) << shift; shift += 7
        if not byte & 0x80: break
    return data[pos:pos + length].decode('utf8', 'replace'), pos + length

data = load('upstream/web/cdn/swf/latest/swf/language/data_library_en.swf')
id_pattern = re.compile(rb'(?<![A-Za-z0-9_])(skill|set|wpn|back|hair|pet|acsy|item)_(\d+)(_\d)?(?![A-Za-z0-9_])')
found = collections.defaultdict(dict)
for match in id_pattern.finditer(data):
    pos, texts = match.end(), []
    try:
        for _ in range(3):
            text, pos = read_string(data, pos)
            texts.append(text)
    except IndexError:
        continue
    clan_text = next((t for t in texts if re.search(r'clan (tournament|war|reward|season)|clan tournament', t, re.I)), None)
    if clan_text:
        found[match.group(1).decode()][match.group(0).decode()] = clan_text
json.dump(found, open('clan-rewards.json', 'w'), indent=1)
for kind, entries in found.items():
    print(kind, len(entries))
    for key in list(entries)[:4]: print('   ', key, '|', entries[key][:110])
