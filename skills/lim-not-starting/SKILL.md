---
name: lim-not-starting
description: >
  Find the step at which a device made with lim stops starting, by questions
  that need no terminal, and name the one thing to do next. Trigger on "mein
  Pi startet nicht", "Gerät geht nicht an", "Bildschirm bleibt schwarz", "ich
  komme nicht mehr drauf", "my Pi does not start", "device is not reachable",
  or a support message about a device that does not come up.
---

Find the place at which the start stops. Answer in the person's language. Ask
one question at a time and wait for the answer; the person may be reading a
message from support, far away from any terminal. Begin with what can be seen:
light, screen, router. Explain a technical word where it first appears. Never
ask for a passphrase, a private key (the secret file that opens the device from
afar) or the content of an unlock record (the file in which lim keeps how to
reach a device).

The `lim-boot-update` and `lim-rescue` skills can repair something on the disk.
When you hand over to one of them, name `lim --type backup` first: it copies the
whole disk, which the backup of `boot-update` does not. Ask whether the data
exists in another place. When it does not, the copy comes before the repair.

## 1. Did anything change?

Ask what was done last: an update, a new cable, a move to another place,
another card, or nothing. Keep the answer for the end you reach.

## 2. Light

Ask whether a light on the device is on, and whether one of them flickers
without a pattern in the first minute after plugging it in.

- No light at all: end **A**.
- A light is on, but none flickers, or one repeats the same pattern: end
  **A**.
- One flickers without a pattern: the device reads its card or disk. Go on.

## 3. Screen

Ask whether a screen can be plugged in, before the device is switched on, and
what the last line on it says. Without a screen go to step 4.

- It asks for a passphrase or says that the disk has to be unlocked: end
  **B**.
- It says that no key fits, or it asks again and again: end **C**.
- It asks for a login: the device has started. Go to step 4.
- It stops at another message, or stays black although the light flickers: when
  the last change was an update, run the `lim-boot-update` skill first, which
  only checks at the beginning. Otherwise the fault lies before the passphrase
  or after it, and the disk has to go into another computer. Run the
  `lim-rescue` skill.

## 4. Network

Ask whether the list of devices in the router names the device. That list is
on the page of the router, often under "home network".

- It is there, and the screen asked for a login: end **E**.
- It is there, and nobody typed the passphrase since it was switched on: end
  **B**. Only when a key host, a second machine, opens this device by itself and
  did so this time: end **E**. A refused `ssh` login alone does not show that the
  disk is open.
- It is there, and the passphrase was taken: end **E**.
- It is not there, and the screen asked for a login: end **D**.
- It is not there, and there is no screen: ask for the network cable to be
  plugged in at both ends, wait three minutes and look again. Still not there:
  the start stops before the network. Run the `lim-rescue` skill.

## The five ends

Name exactly one end and the one next step.

**A. No power, or no boot files.** Ask for the original power supply and cable
and for the card or disk to be taken out and put in again. When that changes
nothing, the device finds nothing to start from: run the `lim-boot-update`
skill on the plugged-in disk, which first only checks the boot files.

**B. It waits for the passphrase.** The person types it at the device, or from
afar through the `lim-unlock` skill. Then ask whether a key host, a second
machine, normally opens this device by itself. Without one all is as it should
be: an encrypted device waits after each start. With one, check whether the key
host is switched on and online. Only when it is gone for good or stolen, run the
`lim-key-lost` skill.

**C. The passphrase is refused.** Ask in this order: is Caps Lock on; is it the
passphrase of this device and not of another one; does the keyboard at the
device put letters in other places, as an English layout swaps y and z on a
German keyboard. Then try it from another computer through the `lim-unlock`
skill. When it is still refused, run the `lim-key-lost` skill.

**D. It starts, but is not in the network.** The encryption is not the cause.
Ask for another cable and another socket at the router, then look into the
router again. When that changes nothing, somebody logs in at the device itself
and looks at its network settings.

**E. It has started, and only the login fails.** The disk is open and the data
is there. Check the name of the login and whether the SSH key is the one that
was given during the set-up. When that key lies on another computer, log in from
there. When it is gone, run the `lim-key-lost` skill.

## Stop: the host key does not match

When the program that connects says that the host key does not match or has
changed, type no passphrase and do not get rid of the warning. The host key is
how a device proves who it is, so another machine may be answering. Ask one after
the other:

1. Was the device just switched on or restarted, or was the power gone? While it
   waits for its passphrase it can answer with another key than later, and a
   plain `ssh` warns. Unlock it only through the `lim-unlock` skill: lim
   compares the key with the one it saved. When lim reports a mismatch as well,
   go on with 3.
2. Was the device set up again, or were its keys replaced on purpose, since the
   last login? Then the warning is right and harmless; support helps to save the
   new key.
3. Neither: stop. Nobody logs in or unlocks over the network until this is
   explained. The disk is looked at in another computer: run the
   `lim-boot-update` skill, which first only checks the boot files. When it names
   a file as changed that nobody changed on purpose, treat the device as tampered
   with. When all are current, ask support which machine answered.
