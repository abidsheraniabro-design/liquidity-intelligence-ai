# Third-party notices

The runtime Python dependencies are installed from PyPI and retain their own
licenses. This file covers the **vendored frontend assets** committed under
`frontend/assets/`, so the dashboard works offline with no build step.

## React 18.3.1

- Files: `react.js`, `react-dom.js`
- Source: https://unpkg.com/react@18.3.1/umd/react.production.min.js and
  https://unpkg.com/react-dom@18.3.1/umd/react-dom.production.min.js
- License: MIT
- Copyright: Meta Platforms, Inc. and affiliates

```
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## htm 3.1.1

- File: `htm.js`
- Source: https://unpkg.com/htm@3.1.1/dist/htm.umd.js
- License: Apache License 2.0
- Copyright: Jason Miller and contributors

See https://github.com/developit/htm/blob/main/LICENSE for the full text.

## Lightweight Charts 4.2.3

- File: `lightweight-charts.js`
- Source: https://unpkg.com/lightweight-charts@4.2.3/dist/lightweight-charts.standalone.production.js
- License: Apache License 2.0
- Copyright: TradingView, Inc.

See https://github.com/tradingview/lightweight-charts/blob/master/LICENSE for
the full text.

## Checksums

```
7a31776e04bd4afde0d4308177d26f377716fcf7e4bd70be590746d6aa594f08  htm.js
c7dda807d662a95b3d257119ed315cec669e3bdf5aaece75c480a39307f23540  lightweight-charts.js
35f4f974f4b2bcd44da73963347f8952e341f83909e4498227d4e26b98f66f0d  react-dom.js
d949f1c3687aedadcedac85261865f29b17cd273997e7f6b2bfc53b2f9d4c4dd  react.js
```

To update an asset, download the new pinned build, record its version, license
and checksum here, then re-run the frontend smoke test.
