# Friends who are away

## Once on your computer: turn on private links

A private link opens a small page on your computer: agree, say a few words, pause, delete. Nothing
else of the app can be reached through it. It needs an address that your friends can open.
[Tailscale Funnel](https://tailscale.com/kb/1223/funnel) gives you one for free.
**This makes that one page reachable from the internet**, and has not been tried with this app yet.

1. Install Tailscale, sign in, and run `tailscale funnel --bg 8766`. It prints an address such as
   `https://my-mac.example.ts.net`.
2. Put `PUBLIC_ADDRESS=https://my-mac.example.ts.net` in `engine/.env` and start Voice Studio again.

Turn it off with `tailscale funnel reset`, and remove the line. Your computer has to be on, with Voice Studio
running, when a friend opens the link.

## For each friend

1. **Friends**, type their name, **Create link**, and send it only to them. It works for 7 days, or
   for good once they have agreed.
2. They read what they agree to, and speak for about 20 seconds. This is how the app tells their
   voice from others.

## In a meeting

1. Join as usual. In Voice Studio, open **Friends** and click **Learn from this meeting**. Tell the
   call that you have it on.
2. Choose what to share. Only the sound is used, never the picture.
   - **Meet in Chrome:** its tab, with tab sound on.
   - **Zoom, Teams or another app:** the entire screen, with system sound on. On a Mac this needs
     macOS 14.2 or later, and permission for the browser in System Settings, Privacy & Security.
3. A sign stays at the top while it is on. Pause or stop at any time.

Your friend's voice is built after about 10 minutes of their speech, once the call is over and the
computer is charging.

## What is kept

- Only speech that clearly matches a friend who agreed. Other people, people talking over each other
  and anything unclear are dropped and not saved.
- Very similar voices can be mistaken for each other. In tests with made-up calls, over 99% of what
  was kept belonged to the right friend. Real calls with noise can be harder.
- Your friend sees when you are learning, and can pause or delete everything with their link.
