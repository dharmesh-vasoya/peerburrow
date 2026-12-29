import SwiftUI

// The colours of the Android app.
extension Color {
    static let brand = pair(0x0B6E69, 0x7FD3CC)
    static let onBrand = pair(0xFFFFFF, 0x003735)
    static let brandSoft = pair(0xD5EBE9, 0x0E4A47)
    static let page = pair(0xF7F9FA, 0x0F171D)
    static let card = pair(0xFFFFFF, 0x18232B)
    static let raised = pair(0xECF0F2, 0x22303A)
    static let ink = pair(0x16232E, 0xE3EAEE)
    static let faint = pair(0x51616E, 0xA3B2BD)
    static let good = pair(0x1D8A4E, 0x4CC27F)
    static let waiting = pair(0xB26A00, 0xF0A33A)

    private static func pair(_ light: UInt32, _ dark: UInt32) -> Color {
        Color(UIColor { $0.userInterfaceStyle == .dark ? colour(dark) : colour(light) })
    }

    private static func colour(_ value: UInt32) -> UIColor {
        UIColor(red: CGFloat(value >> 16 & 255) / 255, green: CGFloat(value >> 8 & 255) / 255,
                blue: CGFloat(value & 255) / 255, alpha: 1)
    }
}

/// The one button that matters most.
struct MainButton: ButtonStyle {
    var wide = false
    @Environment(\.isEnabled) private var enabled

    func makeBody(configuration: Configuration) -> some View {
        configuration.label.fontWeight(.medium).foregroundColor(enabled ? .onBrand : .faint)
            .padding(.horizontal, 18).padding(.vertical, wide ? 13 : 9).frame(maxWidth: wide ? .infinity : nil)
            .background(enabled ? Color.brand : .raised, in: Capsule())
            .opacity(configuration.isPressed ? 0.6 : 1)
    }
}

extension View {
    /// A list or form on our background, with what went wrong on top.
    func ownPage() -> some View {
        scrollContentBackground(.hidden).background(Color.page).scrollDismissesKeyboard(.interactively).modifier(ProblemOnTop())
    }

    /// For codes and names: nothing may change what was typed.
    func asTyped() -> some View {
        textInputAutocapitalization(.never).autocorrectionDisabled()
    }
}

private struct ProblemOnTop: ViewModifier {
    @EnvironmentObject private var model: Model

    func body(content: Content) -> some View {
        content.safeAreaInset(edge: .top, spacing: 0) {
            if !model.problem.isEmpty {
                Button { model.problem = "" } label: {
                    Label(model.problem, systemImage: "exclamationmark.triangle").font(.subheadline)
                        .multilineTextAlignment(.leading).foregroundColor(.red)
                        .frame(maxWidth: .infinity, alignment: .leading).padding(14)
                        .background(Color.red.opacity(0.12), in: RoundedRectangle(cornerRadius: 12))
                        .background(Color.page, in: RoundedRectangle(cornerRadius: 12))
                }
                .padding(.horizontal, 16).padding(.vertical, 8).accessibilityHint("Tap to close")
            }
        }
    }
}

func sizeText(_ size: Int) -> String {
    var value = Double(size)
    if value < 1000 { return "\(size) bytes" }
    for unit in ["KB", "MB"] {
        value /= 1000
        if value < 1000 { return String(format: "%.1f %@", value, unit) }
    }
    return String(format: "%.1f GB", value / 1000)
}

func downloadText(_ download: Download?, _ none: String) -> String {
    switch download?.status {
    case "running": return "\(download?.percent ?? 0)%"
    case "waiting": return "Waiting"
    case "saved": return "Saved"
    case "paused": return "Paused"
    case "failed": return "Not saved"
    default: return none
    }
}
