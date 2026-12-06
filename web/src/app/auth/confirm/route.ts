// Email confirmation link target (supabase/templates/confirmation.html):
// /auth/confirm?token_hash=...&type=email verifies the token hash and sets the cookie session.
import { type NextRequest, NextResponse } from "next/server";

import { AUTH_ERROR_PATH, isConfirmOtpType, safeNextPath } from "@/lib/auth-paths";
import { getSupabaseServerClient } from "@/lib/supabase/server";

export async function GET(request: NextRequest) {
  const { searchParams, origin } = request.nextUrl;
  const tokenHash = searchParams.get("token_hash");
  const type = searchParams.get("type");
  const next = safeNextPath(searchParams.get("next"));

  // Only sign-up confirmation links: the app sends no magic-link, recovery, invite or
  // email-change mails, so those token types are refused here.
  if (tokenHash && isConfirmOtpType(type)) {
    const supabase = await getSupabaseServerClient();
    const { error } = await supabase.auth.verifyOtp({ type, token_hash: tokenHash });
    if (!error) {
      return NextResponse.redirect(new URL(next, origin));
    }
  }
  const failed = new URL(AUTH_ERROR_PATH, origin);
  failed.searchParams.set("reason", "confirm");
  return NextResponse.redirect(failed);
}
