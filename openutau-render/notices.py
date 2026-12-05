#!/usr/bin/env python3
"""Write license notices for a published openutau-render into its directory.

    notices.py <publish-dir> <project.assets.json> <OpenUtau-dir> <dotnet-dir> <source-note>

For every NuGet package that put a file into <publish-dir>, copies the
license (and third-party notice) files the package ships to
<publish-dir>/licenses/<package>.txt; for a package that only names an SPDX
license, writes the standard text of that license (from the SPDX license list)
with the package's copyright line. Also adds the licenses of OpenUtau, of the
.NET runtime and of this repository, and an index, THIRD-PARTY-NOTICES.txt,
listing each package with its version, license and source.
"""
import glob
import json
import os
import re
import sys
import urllib.request
from xml.etree import ElementTree

SPDX = 'https://raw.githubusercontent.com/spdx/license-list-data/main/text/{}.txt'
# packages whose nuspec names no license: the license file of their repository
LICENSE_URLS = {
    'AsyncIO': ('MPL-2.0', 'https://raw.githubusercontent.com/somdoron/AsyncIO/master/LICENSE.md'),
    'Ignore': ('MIT', 'https://raw.githubusercontent.com/goelhardik/ignore/master/LICENSE'),
}
# the LGPL-3.0 is a set of permissions on top of the GPL-3.0, which goes with it
EXTRA = {'NetMQ': 'GPL-3.0-only'}


def nuspec(path):
    root = ElementTree.parse(glob.glob(os.path.join(path, '*.nuspec'))[0]).getroot()
    meta = {e.tag.split('}')[1]: e for e in root.iter() if e.tag.endswith('}metadata')}['metadata']
    get = lambda tag: next((e.text or '' for e in meta if e.tag.split('}')[1] == tag), '')
    lic = next((e for e in meta if e.tag.split('}')[1] == 'license'), None)
    return dict(license=lic.text if lic is not None and lic.get('type') == 'expression' else '',
                licenseUrl=get('licenseUrl'), copyright=get('copyright'), authors=get('authors'),
                projectUrl=get('projectUrl'), repo=next((e.get('url', '') for e in meta
                                                         if e.tag.split('}')[1] == 'repository'), ''))


def license_files(path):
    """License and notice files at the top of an extracted package."""
    return sorted(f for f in os.listdir(path)
                  if re.match(r'(license|copying|thirdpartynotices|third-party-notices)', f, re.I)
                  and os.path.isfile(os.path.join(path, f)))


def spdx_text(expr, cache={}):
    texts = []
    for lid in re.findall(r'[A-Za-z0-9.+-]+', expr):
        if lid in ('AND', 'OR', 'WITH'):
            continue
        if lid not in cache:
            with urllib.request.urlopen(SPDX.format(lid)) as r:
                cache[lid] = r.read().decode()
        texts.append(cache[lid])
    return '\n\n'.join(texts)


def main(pub, assets_path, openutau, dotnet, source_note):
    assets = json.load(open(assets_path))
    target = next(v for k, v in assets['targets'].items() if '/' in k)   # the RID-specific one
    nuget = next(iter(assets['packageFolders']))
    published = set(os.listdir(pub))
    out = os.path.join(pub, 'licenses')
    os.makedirs(out, exist_ok=True)
    index = []
    for key, info in sorted(target.items(), key=lambda kv: kv[0].lower()):
        if info.get('type') != 'package':
            continue
        files = [os.path.basename(f) for kind in ('runtime', 'native') for f in info.get(kind, {})]
        files = [f for f in files if f in published]
        if not files:
            continue
        name, version = key.split('/')
        path = os.path.join(nuget, assets['libraries'][key]['path'])
        meta = nuspec(path)
        lic = meta['license'] or meta['licenseUrl'] or LICENSE_URLS.get(name, ('',))[0]
        if 'deprecateLicenseUrl' in lic:     # the package has its license as a file
            lic = f'see licenses/{name}.txt'
        found = license_files(path)
        with open(os.path.join(out, f'{name}.txt'), 'w') as f:
            f.write(f'{name} {version}\nFiles: {", ".join(files)}\nLicense: {lic}\n'
                    f'Source: {meta["repo"] or meta["projectUrl"]}\n')
            if meta['copyright']:
                f.write(f'{meta["copyright"].strip()}\n')
            for lf in found:
                f.write(f'\n----- {lf} -----\n\n')
                f.write(open(os.path.join(path, lf), encoding='utf-8-sig', errors='replace').read())
            if not found and name in LICENSE_URLS:
                with urllib.request.urlopen(LICENSE_URLS[name][1]) as r:
                    f.write('\n' + r.read().decode())
            elif not found and not meta['license'] and meta['licenseUrl'].startswith('https://'):
                url = re.sub(r'^https://github\.com/([^/]+/[^/]+)/blob/', r'https://raw.githubusercontent.com/\1/',
                             meta['licenseUrl'])
                with urllib.request.urlopen(url) as r:
                    f.write('\n' + r.read().decode())
            elif not found:
                if not meta['license']:
                    sys.exit(f'{name}: no license file and no SPDX expression ({lic})')
                f.write('\n' + spdx_text(meta['license']))
            if name in EXTRA:
                f.write(f'\n----- {EXTRA[name]} -----\n\n' + spdx_text(EXTRA[name]))
        index.append(f'{name} {version}  {lic}  {meta["repo"] or meta["projectUrl"]}')

    def copy(src, dst):
        with open(src, encoding='utf-8-sig', errors='replace') as i, open(os.path.join(out, dst), 'w') as o:
            o.write(i.read())

    here = os.path.dirname(os.path.abspath(__file__))
    copy(os.path.join(openutau, 'LICENSE.txt'), 'OpenUtau.txt')
    copy(os.path.join(dotnet, 'LICENSE.txt'), 'dotnet-runtime.txt')
    copy(os.path.join(dotnet, 'ThirdPartyNotices.txt'), 'dotnet-runtime-ThirdPartyNotices.txt')
    copy(os.path.join(here, '..', 'LICENSE'), 'choir-practice-tools.txt')

    with open(os.path.join(pub, 'THIRD-PARTY-NOTICES.txt'), 'w') as f:
        f.write(f"""openutau-render, a headless renderer on the OpenUtau engine.

{source_note}

It contains:
  - openutau-render itself, MIT: licenses/choir-practice-tools.txt
  - OpenUtau.Core and OpenUtau.Plugin.Builtin, built unmodified from
    OpenUtau's source, MIT: licenses/OpenUtau.txt
  - the .NET runtime, MIT: licenses/dotnet-runtime*.txt
  - the NuGet packages below, unmodified, each with its license in
    licenses/<package>.txt. Their sources are at the given addresses.

The libraries under the LGPL (NetMQ) and the MPL are shipped as separate
files (NetMQ.dll and so on) and can be replaced with other builds.

""")
        f.write('\n'.join(index) + '\n')


if __name__ == '__main__':
    if len(sys.argv) != 6:
        sys.exit(__doc__)
    main(*sys.argv[1:])
