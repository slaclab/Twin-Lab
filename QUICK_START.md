# Quick Start: Dual Viewers with Version Display

## One-Command Start

```bash
python3 run_dual_viewers.py
```

This launches both versions automatically:
- **Baseline (v1)** → http://localhost:7000
- **Complete-baseline (v2)** → http://localhost:7001

Each window displays its bundle version at the top-left!

## What to Look For

In the **top-left corner** of each viewer window, you'll see:

```
43841-baseline          ← This is the mesh/catalog version
live
68 fps  |  timestamp
```

When comparing two versions side-by-side, you'll easily see which is which!

## Manual Start (if needed)

```bash
# Terminal 1 - Baseline v1
python3 -m twin_lab.collision_viewer \
  --offline \
  --revision dsg-000043841-948f9e9f88204dd7a830cc5660375761bfe9807de72a8d18f8ac879abc2e86c8 \
  --port 7000

# Terminal 2 - Complete-baseline v2
python3 -m twin_lab.collision_viewer \
  --offline \
  --bundle 4a977e1d80898540f6801b04c2fb7f3479a528b541a5ce2eea359b1e87d22989 \
  --revision dsg-000043841-948f9e9f88204dd7a830cc5660375761bfe9807de72a8d18f8ac879abc2e86c8 \
  --port 7001
```

Then open both URLs in your browser and arrange the windows side-by-side!

## Troubleshooting

**Port already in use?** 
- Modify `run_dual_viewers.py` to use different ports (e.g., 7002, 7003)
- Or manually start viewers on available ports

**Version not showing?**
- The version should appear immediately after the viewer loads
- Check browser console (F12) for any JavaScript errors
- Refresh the page (F5)

**Want to stop?**
- Press Ctrl+C in the terminal running `run_dual_viewers.py`
- Or close both browser windows

## More Info

- Full documentation: [DUAL_VIEWERS_GUIDE.md](DUAL_VIEWERS_GUIDE.md)
- Implementation details: [IMPLEMENTATION_SUMMARY.md](IMPLEMENTATION_SUMMARY.md)
