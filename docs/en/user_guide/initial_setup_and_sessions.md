---
sidebar_position: 1
---

# First boot and desktop sessions

## Initial setup

Follow the GNOME setup screens if they appear. Some steps depend on the image and account settings. If a login screen appears immediately, go to [desktop sessions](#desktop-sessions).

### Language and keyboard

Choose your display language and the layout that matches your physical keyboard. If a test field is available, check symbols before entering a password. You can change the language, region and keyboard settings later in **Settings**.

### Network and time zone

Connect to a wired or wireless network if prompted. If the wizard permits, you can skip this step and connect from the desktop. Choose your time zone during setup or adjust it under **Date & Time**.

### Account and password

If prompted, enter a display name, username and password. Use the username to sign in. For a preconfigured account, follow the device release instructions and change the initial password under **Users** after signing in.

## Finish setup

Check the language, keyboard and account details, then finish the wizard. If you return to the login screen, sign in with the selected account.

## Desktop sessions

1. Select an account. If available, use **Not listed?** to enter a username manually.
2. To choose a session, open the gear menu before submitting the password. Available sessions depend on the image.
3. Enter your password and press `Enter`. Allow extra time for the first desktop login.

To check the current display protocol, run this in a desktop terminal.

```shell
echo "$XDG_SESSION_TYPE"
```

Typical values are `wayland` and `x11`.

### Lock, sign out and shut down

- Press `Super` + `L` to lock the screen while keeping applications open.
- To sign out, save your work and select **Log Out** in the top-right system menu.
- To restart or shut down, choose the corresponding power action from that menu and confirm.
