import SwiftUI
import UIKit
import SwiftTerm
import Citadel
import NIOCore
import NIOSSH
import UniformTypeIdentifiers

/// SwiftTerm has its own Color type: in this app Color means SwiftUI's
typealias Color = SwiftUI.Color

// Digonto SSH for iPhone and iPad: your servers, a real terminal (vim, htop, nano) and SFTP files.
// Passwords and keys stay in the iPhone's Keychain. No account, no tracking.

enum Dg {
    /// cards and bars: white in light mode, dark plum in dark mode
    static let card = dyn(0xFFFFFF, 0x221A36)
    static let wineFixed = Color(red: 0x8A / 255, green: 0x21 / 255, blue: 0x50 / 255)
    /// a colour that follows the device: light-mode value, dark-mode value
    static func dyn(_ light: UInt32, _ dark: UInt32) -> Color {
        func c(_ v: UInt32) -> UIColor { UIColor(red: CGFloat((v >> 16) & 255) / 255, green: CGFloat((v >> 8) & 255) / 255, blue: CGFloat(v & 255) / 255, alpha: 1) }
        return Color(UIColor { $0.userInterfaceStyle == .dark ? c(dark) : c(light) })
    }
    static let night = Color(red: 0x1D / 255, green: 0x15 / 255, blue: 0x48 / 255)
    static let plum = Color(red: 0x4A / 255, green: 0x1F / 255, blue: 0x6E / 255)
    static let wine = dyn(0x8A2150, 0xFF8FA8)      // text/icons: wine in light, soft rose in dark
    static let ink = dyn(0x1B1040, 0xF3EEFA)
    static let soft = dyn(0x8A7FA6, 0xA99FC4)
    static let paper = dyn(0xF6F2FA, 0x2B2240)
    static let rose = Color(red: 1, green: 0x6F / 255, blue: 0x8E / 255)
    static let amber = Color(red: 1, green: 0xB0 / 255, blue: 0x5A / 255)
    static let deep = dyn(0x2A1241, 0xFFFFFF)
    static let dusk = LinearGradient(colors: [night, plum, wineFixed], startPoint: .topLeading, endPoint: .bottomTrailing)
    static let main = LinearGradient(colors: [rose, amber], startPoint: .leading, endPoint: .trailing)
}

/// asks the person on the main thread and waits for the answer (used by the host key check)
@MainActor final class Asker: ObservableObject {
    struct Q: Identifiable { let id = UUID(); let title: String; let text: String; let answer: (Bool) -> Void }
    @Published var question: Q?
    func ask(_ title: String, _ text: String) async -> Bool {
        await withCheckedContinuation { c in question = Q(title: title, text: text) { c.resume(returning: $0) } }
    }
}

@main
struct DigontoSSHApp: App {
    @StateObject private var store = HostStore()
    var body: some Scene { WindowGroup {
            OpeningHost(title: "Digonto SSH") {
     HostList().environmentObject(store).tint(Dg.wine) 
            }
        } }
}

struct HostList: View {
    @EnvironmentObject var store: HostStore
    @State private var editing: Host?
    @State private var path: [Route] = []
    enum Route: Hashable { case term(Host), files(Host) }

    var body: some View {
        NavigationStack(path: $path) {
            List {
                if store.hosts.isEmpty {
                    Text("No servers yet. Tap + to add one.").foregroundStyle(Dg.soft)
                }
                ForEach(Dictionary(grouping: store.hosts, by: \.group).keys.sorted(), id: \.self) { g in
                    Section(g.isEmpty ? "Servers" : g) {
                        ForEach(store.hosts.filter { $0.group == g }) { h in
                            Button { path.append(.term(h)) } label: {
                                VStack(alignment: .leading, spacing: 2) {
                                    Text(h.title).font(.headline).foregroundStyle(Dg.ink)
                                    Text("\(h.user)@\(h.host)" + (h.port == 22 ? "" : ":\(h.port)")).font(.caption.monospaced()).foregroundStyle(Dg.soft)
                                }
                            }
                            .swipeActions {
                                Button(role: .destructive) { store.remove(h) } label: { Label("Delete", systemImage: "trash") }
                                Button { editing = h } label: { Label("Edit", systemImage: "pencil") }.tint(Dg.plum)
                                Button { path.append(.files(h)) } label: { Label("Files", systemImage: "folder") }.tint(Dg.wineFixed)
                            }
                            .contextMenu {
                                Button("Terminal") { path.append(.term(h)) }
                                Button("Files (SFTP)") { path.append(.files(h)) }
                                Button("Edit") { editing = h }
                                Button("Delete", role: .destructive) { store.remove(h) }
                            }
                        }
                    }
                }
            }
            .navigationTitle("Digonto SSH")
            .toolbar { ToolbarItem(placement: .topBarTrailing) { Button { editing = Host() } label: { Image(systemName: "plus") } } }
            .navigationDestination(for: Route.self) { r in
                switch r {
                case .term(let h): TerminalScreen(host: h)
                case .files(let h): FilesScreen(host: h)
                }
            }
            .sheet(item: $editing) { h in HostEditor(host: h).environmentObject(store) }
        }
    }
}

struct HostEditor: View {
    @EnvironmentObject var store: HostStore
    @Environment(\.dismiss) private var dismiss
    @State var host: Host
    @State private var password = ""
    @State private var key = ""
    @State private var passphrase = ""
    @State private var importing = false
    private var isNew: Bool { !store.hosts.contains { $0.id == host.id } }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("Name", text: $host.name)
                    TextField("Address (192.168.2.42 or example.com)", text: $host.host).textInputAutocapitalization(.never).autocorrectionDisabled().keyboardType(.URL)
                    TextField("Port", value: $host.port, format: .number.grouping(.never)).keyboardType(.numberPad)
                    TextField("User", text: $host.user).textInputAutocapitalization(.never).autocorrectionDisabled()
                }
                Section("Sign in with") {
                    Picker("", selection: $host.useKey) { Text("Password").tag(false); Text("Key").tag(true) }.pickerStyle(.segmented)
                    if host.useKey {
                        TextEditor(text: $key).font(.caption.monospaced()).frame(minHeight: 110)
                            .overlay(alignment: .topLeading) { if key.isEmpty { Text("-----BEGIN OPENSSH PRIVATE KEY-----").font(.caption.monospaced()).foregroundStyle(Dg.soft).padding(6) } }
                        Button("Load a key file…") { importing = true }
                        SecureField("Key passphrase (if it has one)", text: $passphrase)
                    } else {
                        SecureField(isNew ? "Password (empty = ask each time)" : "Password (empty = keep)", text: $password)
                    }
                }
                Section("Optional") {
                    TextField("Group", text: $host.group)
                    TextField("Run after connecting (e.g. tmux attach || tmux)", text: $host.command).textInputAutocapitalization(.never).autocorrectionDisabled()
                }
            }
            .navigationTitle(isNew ? "Add a server" : "Edit server")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") {
                        store.put(host, password: host.useKey ? "" : (password.isEmpty && !isNew ? nil : password),
                                  privateKey: host.useKey ? (key.isEmpty && !isNew ? nil : key) : "", passphrase: host.useKey ? passphrase : "")
                        dismiss()
                    }.disabled(host.host.isEmpty || host.user.isEmpty)
                }
            }
            .fileImporter(isPresented: $importing, allowedContentTypes: [.data, .text, .item]) { r in
                if case .success(let u) = r {
                    let ok = u.startAccessingSecurityScopedResource(); defer { if ok { u.stopAccessingSecurityScopedResource() } }
                    key = (try? String(contentsOf: u, encoding: .utf8)) ?? ""
                }
            }
        }
    }
}

/// the terminal: SwiftTerm draws, Citadel talks to the server
final class TermModel: NSObject, ObservableObject, TerminalViewDelegate {
    @Published var status = "Connecting…"
    @Published var closed = false
    let view: TerminalView
    private var writer: TTYStdinWriter?
    private var client: SSHClient?
    private var task: Task<Void, Never>?
    let host: Host

    init(host: Host) {
        self.host = host
        view = TerminalView(frame: .zero, font: UIFont.monospacedSystemFont(ofSize: 13, weight: .regular))
        super.init()
        view.terminalDelegate = self
        view.nativeBackgroundColor = UIColor(red: 0x14 / 255, green: 0x0E / 255, blue: 0x2E / 255, alpha: 1)
        view.nativeForegroundColor = UIColor(red: 0xE9 / 255, green: 0xE4 / 255, blue: 0xF5 / 255, alpha: 1)
    }

    private var retried = false
    func start(ask: @escaping @Sendable (String, Bool) async -> Bool, askPassword: @escaping () async -> String?) {
        task = Task { [weak self] in
            guard let self else { return }
            do {
                var once: String? = nil      // asked now, used only for this connection
                if !host.useKey && HostStore.password(host).isEmpty {
                    guard let pw = await askPassword() else { await MainActor.run { self.status = "Cancelled"; self.closed = true }; return }
                    once = pw
                }
                let c = try await Connect.client(host, password: once, ask: ask)
                self.client = c
                let size = await MainActor.run { self.view.getTerminal() }
                let req = SSHChannelRequestEvent.PseudoTerminalRequest(wantReply: true, term: "xterm-256color",
                    terminalCharacterWidth: size.cols, terminalRowHeight: size.rows, terminalPixelWidth: 0, terminalPixelHeight: 0, terminalModes: .init([:]))
                await MainActor.run { self.status = "" }
                try await c.withPTY(req) { inbound, outbound in
                    self.writer = outbound
                    if !self.host.command.isEmpty { try await outbound.write(ByteBuffer(string: self.host.command + "\n")) }
                    for try await chunk in inbound {
                        let buf: ByteBuffer
                        switch chunk { case .stdout(let b): buf = b; case .stderr(let b): buf = b }
                        let bytes = Array(buf.readableBytesView)
                        await MainActor.run { self.view.feed(byteArray: bytes[...]) }
                    }
                }
                await MainActor.run { self.status = "Disconnected"; self.closed = true }
            } catch {
                // the first try often fails while the system asks for Local Network access: try once more by itself
                if !self.retried, String(describing: error).contains("NIOConnectionError") {
                    self.retried = true
                    await MainActor.run { self.status = "Connecting…" }
                    try? await Task.sleep(nanoseconds: 1_500_000_000)
                    await MainActor.run { self.start(ask: ask, askPassword: askPassword) }
                    return
                }
                await MainActor.run { self.status = Connect.explain(error, self.host); self.closed = true }
            }
            try? await self.client?.close()
        }
    }

    func stop() { task?.cancel(); Task { try? await client?.close() } }

    /// the whole terminal text (scrollback included) to the clipboard
    func copyAll() {
        let d = view.getTerminal().getBufferAsData()
        UIPasteboard.general.string = String(decoding: d, as: UTF8.self).replacingOccurrences(of: "\r", with: "")
    }

    func send(_ bytes: [UInt8]) {
        guard let w = writer else { return }
        Task { try? await w.write(ByteBuffer(bytes: bytes)) }
    }

    // TerminalViewDelegate
    func send(source: TerminalView, data: ArraySlice<UInt8>) { send(Array(data)) }
    func sizeChanged(source: TerminalView, newCols: Int, newRows: Int) {
        guard let w = writer else { return }
        Task { try? await w.changeSize(cols: newCols, rows: newRows, pixelWidth: 0, pixelHeight: 0) }
    }
    func setTerminalTitle(source: TerminalView, title: String) {}
    func hostCurrentDirectoryUpdate(source: TerminalView, directory: String?) {}
    func scrolled(source: TerminalView, position: Double) {}
    func requestOpenLink(source: TerminalView, link: String, params: [String: String]) {
        if let u = URL(string: link) { DispatchQueue.main.async { UIApplication.shared.open(u) } }
    }
    func bell(source: TerminalView) {}
    func clipboardCopy(source: TerminalView, content: Data) { UIPasteboard.general.string = String(data: content, encoding: .utf8) }
    func iTermContent(source: TerminalView, content: ArraySlice<UInt8>) {}
    func rangeChanged(source: TerminalView, startY: Int, endY: Int) {}
}

struct TermViewWrap: UIViewRepresentable {
    let model: TermModel
    func makeUIView(context: Context) -> TerminalView { model.view }
    func updateUIView(_ v: TerminalView, context: Context) {}
}

struct TerminalScreen: View {
    let host: Host
    @StateObject private var model: TermModel
    @StateObject private var asker = Asker()
    @State private var pwPrompt: CheckedContinuation<String?, Never>?
    @State private var pw = ""
    @State private var showPw = false

    init(host: Host) { self.host = host; _model = StateObject(wrappedValue: TermModel(host: host)) }

    var body: some View {
        VStack(spacing: 0) {
            if !model.status.isEmpty {
                Text(model.status).font(.footnote).foregroundStyle(.white).frame(maxWidth: .infinity, alignment: .leading)
                    .padding(8).background(Dg.wine)
            }
            TermViewWrap(model: model)
        }
        .background(Color(red: 0x14 / 255, green: 0x0E / 255, blue: 0x2E / 255))
        .navigationTitle(host.title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Menu {
                    Button { model.view.copy(nil) } label: { Label("Copy selection", systemImage: "doc.on.doc") }
                    Button { model.copyAll() } label: { Label("Copy all text", systemImage: "doc.on.clipboard") }
                    Button { if let s = UIPasteboard.general.string { model.send(Array(s.utf8)) } } label: { Label("Paste", systemImage: "doc.on.clipboard.fill") }
                    if model.closed { Button { connect() } label: { Label("Connect again", systemImage: "arrow.clockwise") } }
                } label: { Image(systemName: "ellipsis.circle") }
            }
            ToolbarItem(placement: .topBarTrailing) {
                NavigationLink(value: HostList.Route.files(host)) { Image(systemName: "folder") }
            }
        }
        .onAppear { connect(); DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { _ = model.view.becomeFirstResponder() } }
        .onDisappear { model.stop() }
        .alert(asker.question?.title ?? "", isPresented: Binding(get: { asker.question != nil }, set: { if !$0 { asker.question = nil } }), presenting: asker.question) { q in
            Button("Trust") { q.answer(true) }
            Button("Cancel", role: .cancel) { q.answer(false) }
        } message: { q in Text(q.text) }
        .alert("Password for \(host.user)@\(host.host)", isPresented: $showPw) {
            SecureField("Password", text: $pw)
            Button("Connect") { pwPrompt?.resume(returning: pw); pwPrompt = nil; pw = "" }
            Button("Cancel", role: .cancel) { pwPrompt?.resume(returning: nil); pwPrompt = nil }
        }
    }

    private func connect() {
        model.status = "Connecting…"; model.closed = false
        let a = asker; let h = host
        model.start(ask: { fp, changed in
            await a.ask(changed ? "The server key has CHANGED" : "New server",
                        changed ? "\(h.hostPort) now shows a different key:\n\(fp)\nOnly go on if you reinstalled that server."
                                : "First time connecting to \(h.hostPort).\nKey fingerprint:\n\(fp)")
        }, askPassword: {
            await withCheckedContinuation { c in DispatchQueue.main.async { pwPrompt = c; showPw = true } }
        })
    }
}

struct FilesScreen: View {
    let host: Host
    @StateObject private var asker = Asker()
    @State private var client: SSHClient?
    @State private var sftp: SFTPClient?
    @State private var path = "."
    @State private var items: [SFTPPathComponent] = []
    @State private var status = "Connecting…"
    @State private var exportDoc: FileDoc?
    @State private var importing = false

    var body: some View {
        List {
            if !status.isEmpty { Text(status).foregroundStyle(Dg.soft) }
            if path != "/" { Button("⬆  ..") { open(parent()) } }
            ForEach(items, id: \.filename) { e in
                let dir = (e.attributes.permissions ?? 0) & 0o170000 == 0o040000 || e.longname.hasPrefix("d")
                Button {
                    if dir { open(join(e.filename)) } else { download(e.filename) }
                } label: {
                    HStack {
                        Image(systemName: dir ? "folder.fill" : "doc").foregroundStyle(dir ? Dg.amber : Dg.soft)
                        Text(e.filename).foregroundStyle(Dg.ink).lineLimit(1)
                        Spacer()
                        if !dir, let s = e.attributes.size { Text(ByteCountFormatter.string(fromByteCount: Int64(s), countStyle: .file)).font(.caption).foregroundStyle(Dg.soft) }
                    }
                }
                .swipeActions { Button(role: .destructive) { remove(e.filename, dir: dir) } label: { Label("Delete", systemImage: "trash") } }
            }
        }
        .navigationTitle(path)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar { ToolbarItem(placement: .topBarTrailing) { Button { importing = true } label: { Image(systemName: "square.and.arrow.up") } } }
        .task { await start() }
        .onDisappear { Task { try? await sftp?.close(); try? await client?.close() } }
        .alert(asker.question?.title ?? "", isPresented: Binding(get: { asker.question != nil }, set: { if !$0 { asker.question = nil } }), presenting: asker.question) { q in
            Button("Trust") { q.answer(true) }
            Button("Cancel", role: .cancel) { q.answer(false) }
        } message: { q in Text(q.text) }
        .fileExporter(isPresented: Binding(get: { exportDoc != nil }, set: { if !$0 { exportDoc = nil } }), document: exportDoc, contentType: .data,
                      defaultFilename: exportDoc?.name) { _ in exportDoc = nil }
        .fileImporter(isPresented: $importing, allowedContentTypes: [.item], allowsMultipleSelection: true) { r in
            if case .success(let urls) = r { upload(urls) }
        }
    }

    private func join(_ n: String) -> String { path.hasSuffix("/") ? path + n : path + "/" + n }
    private func parent() -> String { let p = (path as NSString).deletingLastPathComponent; return p.isEmpty ? "/" : p }

    private func start() async {
        let a = asker; let h = host
        do {
            let c = try await Connect.client(host) { fp, changed in
                await a.ask(changed ? "The server key has CHANGED" : "New server", "\(h.hostPort)\n\(fp)")
            }
            client = c
            let s = try await c.openSFTP()
            sftp = s
            path = try await s.getRealPath(atPath: ".")
            await load()
        } catch { status = Connect.explain(error, host) }
    }

    private func open(_ p: String) { path = p; Task { await load() } }

    private func load() async {
        guard let s = sftp else { return }
        status = "Loading…"
        do {
            let names = try await s.listDirectory(atPath: path)
            items = names.flatMap(\.components).filter { $0.filename != "." && $0.filename != ".." }
                .sorted { ($0.longname.hasPrefix("d") ? 0 : 1, $0.filename.lowercased()) < ($1.longname.hasPrefix("d") ? 0 : 1, $1.filename.lowercased()) }
            status = ""
        } catch { status = "Error: \(error.localizedDescription)" }
    }

    private func download(_ name: String) {
        guard let s = sftp else { return }
        status = "Downloading \(name)…"
        Task {
            do {
                let buf = try await s.withFile(filePath: join(name), flags: .read) { try await $0.readAll() }
                exportDoc = FileDoc(name: name, data: Data(buf.readableBytesView)); status = ""
            } catch { status = "Error: \(error.localizedDescription)" }
        }
    }

    private func upload(_ urls: [URL]) {
        guard let s = sftp else { return }
        Task {
            for u in urls {
                let ok = u.startAccessingSecurityScopedResource(); defer { if ok { u.stopAccessingSecurityScopedResource() } }
                guard let d = try? Data(contentsOf: u) else { continue }
                status = "Uploading \(u.lastPathComponent)…"
                do {
                    try await s.withFile(filePath: join(u.lastPathComponent), flags: [.write, .create, .truncate]) { f in
                        try await f.write(ByteBuffer(bytes: [UInt8](d)), at: 0)
                    }
                } catch { status = "Error: \(error.localizedDescription)"; return }
            }
            await load()
        }
    }

    private func remove(_ name: String, dir: Bool) {
        guard let s = sftp else { return }
        Task {
            do { if dir { try await s.rmdir(at: join(name)) } else { try await s.remove(at: join(name)) } } catch { status = "Error: \(error.localizedDescription)" }
            await load()
        }
    }
}

struct FileDoc: FileDocument {
    static var readableContentTypes: [UTType] { [.data] }
    let name: String
    let data: Data
    init(name: String, data: Data) { self.name = name; self.data = data }
    init(configuration: ReadConfiguration) throws { name = "file"; data = configuration.file.regularFileContents ?? Data() }
    func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper { FileWrapper(regularFileWithContents: data) }
}
