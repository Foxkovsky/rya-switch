import AppKit
import SwiftUI

private func convert(_ text: String, flags: UInt32) -> String {
    var units = Array(text.utf16)
    units.withUnsafeMutableBufferPointer { buffer in
        if let base = buffer.baseAddress, !buffer.isEmpty {
            rya_switch_utf16(base, buffer.count, flags)
        }
    }
    return String(decoding: units, as: UTF16.self)
}

@main
struct Launcher {
    @MainActor
    static func main() {
        // Exercise the same Swift → Rust bridge without starting an AppKit session.
        if CommandLine.arguments.dropFirst().first == "--self-test" {
            let cases: [(String, UInt32, String)] = [
                ("", 0, ""), ("Ghbdtn!\r\n🙂", 0, "Привет!\r\n🙂"),
                ("руддщ", 1, "hello"), ("\\", 2, "ё"), ("@", 4, "Э"),
                ("ёЭ", 7, "#@"),
            ]
            for (input, flags, expected) in cases {
                guard convert(input, flags: flags).utf16.elementsEqual(expected.utf16) else {
                    fatalError("Ошибка проверки раскладки (флаги \(flags))")
                }
            }
            print("RЯ Switch · macOS · \(cases.count) проверок пройдено")
            return
        }
        RyaSwitchApp.main()
    }
}

private struct RyaSwitchApp: App {
    var body: some Scene {
        Window("RЯ Switch", id: "converter") {
            ContentView()
                .frame(minWidth: 660, minHeight: 360)
        }
        .defaultSize(width: 800, height: 480)
    }
}

// Plain NSTextView keeps quotes, dashes and misspelled words exactly as typed.
private struct PlainText: NSViewRepresentable {
    @Binding var text: String
    let label: String
    let editable: Bool

    final class Coordinator: NSObject, NSTextViewDelegate {
        let binding: Binding<String>

        init(_ binding: Binding<String>) {
            self.binding = binding
        }

        func textDidChange(_ notification: Notification) {
            guard let view = notification.object as? NSTextView else { return }
            binding.wrappedValue = view.string
        }
    }

    func makeCoordinator() -> Coordinator { Coordinator($text) }

    func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSTextView.scrollableTextView()
        guard let view = scroll.documentView as? NSTextView else { return scroll }
        view.isRichText = false
        view.importsGraphics = false
        view.isEditable = editable
        view.isSelectable = true
        view.allowsUndo = editable
        view.isAutomaticSpellingCorrectionEnabled = false
        view.isAutomaticDashSubstitutionEnabled = false
        view.isAutomaticQuoteSubstitutionEnabled = false
        view.isAutomaticTextReplacementEnabled = false
        view.isAutomaticTextCompletionEnabled = false
        view.isAutomaticLinkDetectionEnabled = false
        view.isContinuousSpellCheckingEnabled = false
        view.font = .systemFont(ofSize: 16)
        view.textContainerInset = NSSize(width: 8, height: 10)
        view.setAccessibilityLabel(label)
        if editable {
            view.delegate = context.coordinator
            DispatchQueue.main.async { view.window?.makeFirstResponder(view) }
        }
        return scroll
    }

    func updateNSView(_ scroll: NSScrollView, context: Context) {
        guard let view = scroll.documentView as? NSTextView, !view.hasMarkedText(),
              !view.string.utf16.elementsEqual(text.utf16) else { return }
        view.string = text
    }
}

private struct ContentView: View {
    @State private var input = ""
    @State private var output = ""
    @State private var russianMac = true
    @State private var englishGB = false
    @State private var feedback = ""

    var body: some View {
        VStack(spacing: 16) {
            HStack(spacing: 24) {
                Picker("Русская", selection: $russianMac) {
                    Text("Mac").tag(true)
                    Text("PC").tag(false)
                }
                Picker("Английская", selection: $englishGB) {
                    Text("US").tag(false)
                    Text("GB").tag(true)
                }
            }
            .pickerStyle(.segmented)
            HStack(spacing: 16) {
                editor("Исходный текст", text: $input, editable: true)
                editor("Результат", text: .constant(output), editable: false)
            }
            HStack(spacing: 12) {
                Group {
                    Button("EN → RU") { correct(reverse: false) }
                        .keyboardShortcut(.return, modifiers: .command)
                        .buttonStyle(.borderedProminent)
                    Button("RU → EN") { correct(reverse: true) }
                        .keyboardShortcut(.return, modifiers: [.command, .shift])
                }
                .disabled(input.isEmpty)
                Spacer()
                Text(feedback).foregroundStyle(.secondary)
                Button("Копировать", action: copyResult)
                    .keyboardShortcut("c", modifiers: [.command, .shift])
                    .disabled(output.isEmpty)
            }
            .controlSize(.large)
        }
        .padding(20)
        .onChange(of: input) { _ in invalidate() }
        .onChange(of: russianMac) { _ in invalidate() }
        .onChange(of: englishGB) { _ in invalidate() }
    }

    private func editor(_ label: String, text: Binding<String>, editable: Bool) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(label).font(.headline)
            PlainText(text: text, label: label, editable: editable)
                .clipShape(RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).stroke(Color(nsColor: .separatorColor)))
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private func invalidate() {
        output = ""
        feedback = ""
    }

    private func correct(reverse: Bool) {
        let flags: UInt32 = (reverse ? 1 : 0) | (russianMac ? 2 : 0) | (englishGB ? 4 : 0)
        output = convert(input, flags: flags)
        feedback = ""
    }

    private func copyResult() {
        guard !output.isEmpty else { return }
        let pasteboard = NSPasteboard.general
        pasteboard.clearContents()
        feedback = pasteboard.setString(output, forType: .string)
            ? "Скопировано" : "Не удалось скопировать"
    }
}
