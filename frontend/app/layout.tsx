import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "CoLearn",
  description: "Learn together — matched by what you're actually learning.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
