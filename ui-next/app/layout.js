import "./globals.css";
import "./mira.css";
import { DM_Mono, Manrope } from "next/font/google";

const manrope = Manrope({
  subsets: ["latin"],
  variable: "--font-manrope",
  display: "swap",
});

const dmMono = DM_Mono({
  subsets: ["latin"],
  weight: ["400", "500"],
  variable: "--font-dm-mono",
  display: "swap",
});

export const metadata = {
  title: "Mira — Assistant vocal du robot",
  description: "Interface de contrôle et d'échange vocal avec le robot",
};

export const viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
};

export default function RootLayout({ children }) {
  return (
    <html lang="fr" className={`h-full antialiased ${manrope.variable} ${dmMono.variable}`}>
      <body className="h-full min-h-full flex flex-col overflow-hidden">{children}</body>
    </html>
  );
}
