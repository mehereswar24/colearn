import type { Metadata } from "next";
import { JetBrains_Mono, Schibsted_Grotesk, Source_Serif_4 } from "next/font/google";
import "./globals.css";

const ui = Schibsted_Grotesk({ subsets: ["latin"], variable: "--font-ui" });
const serif = Source_Serif_4({ subsets: ["latin"], variable: "--font-serif" });
const jbmono = JetBrains_Mono({ subsets: ["latin"], variable: "--font-jbmono" });

export const metadata: Metadata = {
  title: "CoLearn — learn together",
  description:
    "An AI assistant that quietly connects you with people learning the same things.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en"
      className={`${ui.variable} ${serif.variable} ${jbmono.variable}`}>
      <body>{children}</body>
    </html>
  );
}
