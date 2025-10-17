# Recoll Document Search Plugin for Wox 2

> [한국어](README.ko.md) | English

A Wox 2 plugin that enables you to search documents using Recoll directly from the Wox launcher.

## 🚀 Features

- **Multi-profile support**: Search across multiple Recoll databases simultaneously
- **Parallel search**: Uses multi-threading to search all profiles in parallel for fast results
- **Display comprehensive document information**:
  - Profile name (which database the document is from)
  - Document title
  - Author information
  - Modified date
  - MIME type
  - Abstract/preview
- **Multiple actions**:
  - Open document in default application
  - Copy file path to clipboard
- **Custom recollq flags**: Add extra command-line flags to recollq searches
- Cross-platform support (Windows, Linux, macOS)

## 📦 Installation

1. Go to the Wox plugin directory:
   - **macOS**: `~/.wox/wox-user/plugins/`
   - **Windows**: `%APPDATA%\Wox\plugins\`
   - **Linux**: `~/.config/wox/plugins/`

2. Clone or download this repository into the plugins directory

3. Install Recoll on your system:
   - **macOS**: `brew install recoll`
   - **Linux**: `apt install recoll` or `dnf install recoll`
   - **Windows**: Download from http://www.recoll.org/

4. Restart Wox

## 📋 Requirements

### Required
- **Recoll** - Full-text search tool with desktop and web interface
  - macOS: `brew install recoll`
  - Linux: `apt install recoll` or `dnf install recoll`
  - Windows: Download from http://www.recoll.org/

## ⚙️ Configuration

Configure your Recoll settings in the plugin:

```json
{
  "recoll-path": "/usr/local/bin/recollq",
  "extra-flags": "-a",
  "profiles": [
    {
      "profile": "Default",
      "recoll-config": "~/.recoll"
    },
    {
      "profile": "Documents",
      "recoll-config": "~/.recoll-docs"
    },
    {
      "profile": "Work",
      "recoll-config": "~/.recoll-work"
    }
  ]
}
```

### Configuration Fields

- **recoll-path**: Full path to recollq binary. Leave empty to search in PATH.
  - Example: `/usr/local/bin/recollq`
- **extra-flags**: Additional command-line flags to pass to recollq
  - Example: `-a` (show all fields)
  - Example: `-a -A` (show all fields and abstracts)
- **profiles**: Array of Recoll database configurations to search
  - Each profile should have a `profile` name and `recoll-config` path to the Recoll config directory

## 🔍 Usage

### Trigger Keywords

- `*` - Global trigger (searches on all queries)
- `recoll` - Explicit document search trigger

### Query Examples

#### Simple Query
```
recoll machine learning
```
Searches for documents containing "machine learning"

#### Field-specific Search
```
recoll author:john title:report
```
Searches for documents by author "john" with "report" in the title

#### File Type Search
```
recoll ext:pdf budget
```
Searches for PDF files containing "budget"

### Supported Recoll Query Syntax

The plugin passes queries directly to Recoll, so you can use any Recoll query syntax:
- `author:` - Search by author
- `title:` - Search in document title
- `ext:` - Search by file extension
- `dir:` - Search in specific directory
- `mime:` - Search by MIME type
- Boolean operators: `AND`, `OR`, `NOT`
- Phrases: Use quotes for exact phrases, e.g., `"machine learning"`

For more details, see [Recoll query language documentation](http://www.recoll.org/usermanual/webhelp/docs/RCL.SEARCH.LANG.html)

