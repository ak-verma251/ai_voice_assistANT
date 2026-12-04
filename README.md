<div align="center">

# HunarSathi — Multilingual Voice Assistant for Jammu & Kashmir Crafts

**Speak naturally in your own language. Shop, verify authenticity, track orders, and explore authentic Jammu & Kashmir handicrafts — hands-free.**

[![Languages](https://img.shields.io/badge/Languages-23%20Indian%20Languages-0e7490?style=for-the-badge)](#languages-you-can-speak)
[![Focus](https://img.shields.io/badge/J%26K%20Priority-Kashmiri%20%C2%B7%20Dogri%20%C2%B7%20Urdu%20%C2%B7%20Punjabi-d97706?style=for-the-badge)](#languages-you-can-speak)
[![Privacy](https://img.shields.io/badge/Privacy-No%20Audio%20Saved-059669?style=for-the-badge)](#safe-trusted--private)

</div>

---

## What Is HunarSathi?

**HunarSathi** is the smart voice guide for **HunarLink**, an online marketplace celebrating genuine, government-verified handicrafts from **Jammu and Kashmir**.

Instead of forcing buyers and artisans to type long searches or speak only in English, HunarSathi lets anyone simply **press one button and talk naturally** — whether they speak **Kashmiri, Dogri, Urdu, Punjabi, Hindi, or English**, or mix languages together the way people speak in real life.

---

## Why People Love Using It

- **Built for Everyday Speech:** Mix Hindi and English, switch from English to Dogri mid-conversation, or let **Auto-Detect** figure out your language automatically.
- **Interrupt Anytime, Just Like a Real Person:** Don't want to wait for a long answer? Start speaking while HunarSathi is talking and it stops right away to listen to you.
- **No Made-Up Numbers:** HunarSathi checks real HunarLink records before telling you prices, stock counts, craft details, or order status.
- **Voice + Clear On-Screen Text:** Every reply is spoken aloud and displayed cleanly on screen (including right-to-left scripts like Kashmiri and Urdu).
- **Futuristic Command Screen:** Features a responsive interactive sound core that reacts visually as you listen, think, and speak.

---

## What You Can Ask HunarSathi

| Topic | Example Questions You Can Ask |
| :--- | :--- |
| **Find Crafts** | *"Show me authentic Pashmina shawls under ₹40,000."* |
| **Compare & Learn** | *"Compare the carved walnut chest and the Ring Pashmina, and tell me how to care for Pashmina."* |
| **Explore Cities & Clusters** | *"Which master artisans work in Srinagar, Anantnag, or Jammu & Kashmir clusters?"* |
| **Check Authenticity (GI Seal)** | *"How do I know this craft is 100% original and GI-certified?"* |
| **Track Your Order** *(Signed-in users)* | *"Where is my order `HL-ORD-2026-7814` right now?"* |
| **Bulk / Wholesale Quotes** | *"I need 25 Pashmina stoles for corporate gifting. What is the bulk price?"* |
| **Shopping Policies** | *"How does Verify-on-Delivery escrow payment or the 7-day return policy work?"* |

### Craft Guilds Covered
1. **Pashmina & Cashmere**
2. **Walnut Woodcraft**
3. **Kani Jamawar & Sozni Embroidery**
4. **Papier-Mâché**
5. **Kashmiri Silk Rugs**

---

## Languages You Can Speak

HunarSathi supports **23 Indian languages**, with special care for the languages of Jammu and Kashmir:

| Priority Languages | Script Shown On Screen | Quick Highlights |
| :--- | :--- | :--- |
| **Kashmiri** (`کٲشُر`) | Right-to-Left & Devanagari | Understands natural Kashmiri & replies in spoken Kashmiri |
| **Dogri** (`डोगरी`) | Devanagari | Understands spoken Dogri & replies quickly in natural Dogri voice |
| **Urdu** (`اردو`) | Right-to-Left | Polite conversational Urdu voice and clear script |
| **Punjabi** (`ਪੰਜਾਬੀ`) | Gurmukhi | Natural Punjabi speech and clear voice choices |
| **Hindi** (`हिन्दी`) | Devanagari | Multiple friendly voice options + Hinglish support |
| **English** | Latin | Clear Indian English support |

> **Plus 17 more Indian languages** selectable anytime from the dropdown menu: Bengali, Tamil, Telugu, Gujarati, Kannada, Malayalam, Marathi, Odia, Assamese, Nepali, Konkani, Sindhi, Sanskrit, Santali, Manipuri, Bodo, and Maithili.

---

## How a Conversation Works (4 Simple Steps)

```text
  1. You Tap & Speak         2. Smart Understanding         3. Verified Lookup          4. Clear Voice Reply
 ┌───────────────────┐      ┌─────────────────────┐      ┌───────────────────┐      ┌─────────────────────┐
 │ Tap "Start        │ ───▶ │ Spots your language │ ───▶ │ Checks real craft │ ───▶ │ Speaks back in your │
 │ Conversation" and │      │ (even mixed words)  │      │ prices, GI tags,  │      │ language + shows    │
 │ ask anything      │      │ automatically       │      │ & order updates   │      │ text on screen      │
 └───────────────────┘      └─────────────────────┘      └───────────────────┘      └─────────────────────┘
```

---

## Safe, Trusted & Private

- **Microphone Stays Off Until You Click:** HunarSathi never turns on your microphone automatically when you open the page. Listening starts only after you tap **Start Conversation** (or click the center orb).
- **No Voice Recordings Saved:** Your voice is processed live to understand your words and is **never stored** on disk.
- **Account Privacy Protected:** Anyone can browse crafts and policies, while personal order tracking and seller business stats work only for verified signed-in users.
- **Double Confirmation for Bulk Orders:** Before submitting any formal wholesale request, HunarSathi reads back your summary and waits for your explicit *"Yes, confirm"*.
- **Confidentiality:** Keeps personal user data and internal assistant workings private during conversations.

---

## Quick Start Guide (Windows)

Follow these 3 simple steps to launch HunarSathi on your computer:

### 1. Add Your Service Keys
1. Copy the template file [`.env.example`](.env.example) and save the copy as `.env` in the main folder.
2. Open `.env` in Notepad and paste your keys into these two lines:
   ```ini
   SARVAM_API_KEY=paste_your_key_here
   GEMINI_API_KEY=paste_your_key_here
   ```
   *(If you don't have a Python environment set up yet, create `.venv` once and run `pip install -r requirements.txt`.)*

### 2. Start the App (One Click)
Double-click **[`start-all.cmd`](start-all.cmd)** in the project folder.  
It opens two small terminal windows automatically — one for the voice brain and one for the screen interface:
- Want to start only the voice engine? Use [`start-backend.cmd`](start-backend.cmd).
- Want to start only the screen interface? Use [`start-frontend.cmd`](start-frontend.cmd).

### 3. Open & Talk
1. Open your browser to **`http://localhost:5173`**.
2. Pick **Auto** (or choose Kashmiri, Dogri, Urdu, Punjabi, Hindi, or English).
3. Click **Start Conversation** (or the glowing center circle), allow microphone permission, and ask your first question!

---

## Quick Guide to Screen Buttons

| Button | What It Does |
| :--- | :--- |
| **Start Conversation / Center Orb** | Turns on the mic and connects your live voice session |
| **Mute / Unmute** | Pauses your microphone briefly without ending the session |
| **Send Turn** | Tells HunarSathi you finished speaking right away |
| **Interrupt** | Stops HunarSathi mid-sentence if you want to jump in |
| **Stop** | Turns off the microphone cleanly |
| **Clear** | Clears the conversation history on your screen |
| **ACCESS** *(top-right)* | Optional login token box for testing buyer or seller accounts |

---

## Inside This Folder (Plain-English Map)

| File / Folder | What It Is For |
| :--- | :--- |
| `start-all.cmd` | One-click launcher that opens both the voice engine and web screen |
| `frontend/` | Everything you see and interact with in your browser |
| `backend/` | The voice brain that listens, understands languages, checks catalog info, and speaks back |
| `models/` | Local voice files (used so Dogri can speak quickly right from your own machine) |
| `requirements.txt` | List of required software tools for running on your PC or in the cloud |
| `tests/` | Automated safety and quality checks |
| `docs/` | Detailed architecture notes and pitch scripts (see [`docs/MODEL_PIPELINE.md`](docs/MODEL_PIPELINE.md) and [`docs/JUDGE_PRESENTATION_SCRIPT.md`](docs/JUDGE_PRESENTATION_SCRIPT.md)) |
